# Overhaul v2, step 1: the value V and the candidate generator, fitted (2026-11-05)

Status (build, 2026-11-05 evening): implemented as `bloonsim/decision/plan/` (package named `plan`, not `planner`:
`decision/planner.py` exists). Departures recorded by the orchestrator: the lives term is the expectation over every
weighted branch (the "rush" branch weighted by `rush_profile.json rounds[r].rate`, never bounding survival: the owner's
"a threat is a reserve, never a pre-emptive buy"); the defence term prices ADDED steps only and a candidate's own sale
proceeds come off E (V had rewarded selling defence); the (a) / (g) escapes read the hold's real-field branch; (a) requires
a first farm from round 1; new rule (g) "sell only when a rush is on the field"; (c) compares the price alone (the penalty
is in V); his bank balances are subtracted only from an estimated cash; the attack generator consumes the kill scan's
verdict rather than running the lattice. Acceptance §6: 12 of 12 pass (m18 t7801 as "keeps the hold's worst-branch lives").

Spec for the Opus implementers of `docs/decision/OVERHAUL_V2_2026-11-05.md` §2 (one planner, one value, every tick;
horizons in ticks). Every constant below names its source. Owner rules folded in (2026-11-05): decisions per tick;
upgrades before new towers; pressure is value; "abandon whatever that fallback method is, only the newest strategy
should ever work, dont schedule things, make decisions based on sim results": **no line step ever emits a purchase**,
the pro lines / book are data (spots, tier paths, the round-1 opening set), `bloonsim/players/strategies/*.json` and
every fallback to them are deleted (match 21 ran on `meta.json`: `compute.base = "meta"`, `summary.json line: null`,
`prolines.py:594` / `:1100` `strategy_line("meta")` fallback; analysis.md §3b).

Data sources: the pro replay dataset (`propos.select_records(rooms="pro")`: 285 matches, 570 player-matches,
`real_matches` manifest 4697fac…), read with the scratch scripts `v2_extract.py` / `v2_fit2.py` / `v2_fit3.py`
(scratchpad; the fit tool of §7 re-creates them in `tools/fit_value.py`). Per-round rows: both players' round-start
`round_state` (tick, cash, income, lives, farms) plus the board rebuilt from `actions` (tiers, sales, powers used):
10,882 rows (5,441 wins; symmetric by construction), 2,824 rows r1-5, 2,696 r6-10, 2,240 r11-15, 1,498 r16-20, 1,624 r21+.

## 1. The value V

### 1.1 The fit (what the pro data says)

Logistic regression of the match winner on round-start gaps (ours minus his), 5-fold cross-validation by match
(folds = sorted match ids mod 5), Newton on standardised features, L2 1e-6. Economy rate = `income x payouts in the
round` (`econ.round_ticks(gd, r) / 360`, `give_cash_timer` 6 s) `+ econ.farm_rate(gd, farms)`; R_rem(r) =
`farm_curve.json rounds[r].rem_rounds.p50` (>= 3, `econ.min_rem_rounds`); defence steps = non-farm tiers + non-farm
towers; powers left = loadout powers minus `ActivatePower` uses.

| features (gaps) | CV acc | acc on decisive rows (p outside 0.45-0.55) | AUC | AUC r6-10 / r11-15 / r16-20 / r21+ | coefficients per natural unit |
|---|---|---|---|---|---|
| lives | 0.535 | 0.567 (39 % decisive) | 0.558 | 0.630 / 0.598 / 0.553 / 0.436 | lives 0.00516 |
| lives, forward economy E = cash + rate x R_rem | 0.525 | 0.556 | 0.545 | 0.627 / 0.594 / 0.548 / 0.378 | lives 0.00516, E 1.4e-07 (nil) |
| lives, rate x R_rem, cash, powers, def steps | 0.545 | 0.607 (44 %) | 0.581 | 0.629 / 0.605 / 0.559 / 0.607 | lives 0.00576, rate x R_rem 5.42e-06 / $, cash -4.59e-06 / $, powers 0.026 / use, def steps -0.00671 / step |
| + farms count | 0.576 | 0.619 (51 %) | 0.609 | 0.671 / 0.634 / 0.580 / 0.618 | lives 0.00658, powers 0.0296, def -0.00466, farms +0.196 / farm, E -1.4e-06 |

Findings the design must respect: (i) a round-start position predicts the pro winner weakly (AUC 0.55-0.61): the
match is decided by what happens next (rush events, the natural late rounds), so the engine fork to H, not the
position, carries most of V; (ii) the strongest single economy signal is the **farm count** (+0.196 logit per farm,
the pros' "farm early"), but a count is gameable (six 0-0 farms) and is not used in V, it becomes invariant (a);
(iii) **cash at round start has a negative coefficient** (unspent cash = behind on building, a confound of the
dataset, not a value: a fork's cash at H is an asset), so V prices cash at the forward-economy rate, never at the
fitted sign; (iv) defence steps beyond his cost logit (the owner's "over defending"); (v) a power held is worth
0.026 logit = 4.5 lives-equivalents (0.026 / 0.00576): the fitted price of "keep boosts for later".

### 1.2 Definition (module `decision/planner/value.py`)

For a candidate c forked to the horizon H (§2) under his branches b (§4), read at H per branch: our lives L_b, his
lives L'_b, our economy E_b, his economy E'_b, our defence steps D_b, his D'_b, our powers left P_b, his P'_b, dead_b.

    E_b  = cash_H + (uncollected_H + expired_H) x 0.98 + bank_H + income_H x P_rem + farm_rate_H x R_rem x 0.98
           + sell_H                                          (econ.terminal_value + econ.bank_split, as today)
    E'_b = the same read on his side of the fork; his bank balances count as `bank_H` never as cash (§4)
    logit(c) = beta_L x (L_worst - EV_b[L'_b]) + beta_E x (EV_b[E_b] - EV_b[E'_b]) + beta_P x (P - EV_b[P'_b])
               - beta_D x (D - EV_b[D'_b])
    beta_L = 0.00576 / life, beta_E = 5.42e-06 / $, beta_P = 0.026 / use, beta_D = 0.00671 / step   (row 3, §1.1)
    V(c)   = 0                                   if any plausible branch (§4.3) has dead_b   [survival bound]
           = sigmoid(logit(c))                    otherwise

L_worst = min over the plausible branches of our lives at H (the worst case bounds survival, owner decision §5.2 of
the plan); his lives lost, his economy, his powers, his defence spend enter as expectations over the branches
(pressure: a send that makes him sell farms lowers E'_b, one that makes him buy defence raises D'_b and lowers his
cash; both raise V). The constants live in `bloonsim/decision/value_fit.json` (schema `value_fit/1`: the dataset
manifest sha, n rows, the coefficients, the CV table) written by `tools/fit_value.py`; `value.py` reads the file,
no literal in code. A candidate whose fork errors is dropped with `plan: <label> fork error <note>`.

The logit is linear, so V ranks candidates by one scalar; the exchange rate it implies: one life = $1,063 of forward
economy (0.00576 / 5.42e-06), one defence step = $1,238, one power use = $4,797. Ties within 1e-4 of V: the cheaper
cash outlay, then the fewer actions, then hold.

## 2. The horizon H (ticks)

    H = min(t + 4800, max(T_clear, t + 720, t + 593, T_blimp))        (econ.horizon_max_ticks 4800 = the cap)

* T_clear: the fork's own stop, every bloon on either field dead or leaked and no queued wave (the kill finder's
  "rush gone" + the scan's "field end"): the fork runs until both fields are clear, read in the fork, not guessed.
* t + 720: the next two income payouts (`give_cash_timer` 6 s = 360 ticks).
* t + 593: the floor `plan.horizon_ticks` = the pro p50 gap between a pro's consecutive decision episodes
  (purchases, sales, non-eco sends, powers; actions closer than `rush_burst.json meta.rush_gap_ticks` 180 are one
  episode): pooled p25 372 / p50 593 / p75 943 ticks over 17,309 episode gaps; by round r1-10 636, r11-20 567, r21+
  541. (The raw click gap is p50 33 ticks: that is a burst, not a decision.)
* T_blimp: a MOAB-class bloon on either field or in either queue: the kill finder's horizon rule (last spawn + the
  slowest bloon's crossing x 1.1 + 2 s, `analysis.coverage.rush_tail_s`); a BFB crosses in ~3,200 ticks (m14
  analysis: the 1,247-tick window read "0 of 103" with three BFBs on the field).
* Decision period: 60 ticks (plan §2), re-planned early on an event: a new wave on either track, a change of his
  board, a lives change, a purchase result. The plan's later steps are at `t + k x enact_ticks` (`econ.enact_ticks`
  48, the enactment latency) and are re-evaluated every period against the new position.

## 3. Candidates (module `decision/planner/candidates.py`)

One `Candidate(label, kind, actions: ((tick_offset, Action), ...), cost, sales, origin)`; generated, never ranked,
by the existing generators called as pure functions on the position. Fork budget per decision K = 320 forks
(8 workers x `scan.max_forks` 40, the one think today), branches B <= 5 (§4) => <= 64 candidates after pruning.
Today's baseline (summary.json `pool`): m14 36,729 jobs / 26,593 consumed / 1,101 fork-s; m17 28,233 / 19,023 /
1,151 s; m18 16,751 / 12,164 / 488 s; m19 13,233 / 9,189 / 404 s; m20 24,351 / 14,408 / 607 s; m21 37,432 /
27,121 / 513 s (10,317 speculative wasted) over 27,958 ticks = 58 consumed forks per 60-tick period, peaks of 84-141
per threat think; ~19 ms CPU per fork (m21: 86.9 M ticks, 3,200 ticks per fork): 320 forks to H ~1,000 ticks fit one
period at 8 workers, a blimp horizon degrades to the priority order below.

Generators (every one affordable from cash + the candidate's own sales + the window's income to its tick, else
dropped `unaffordable`):

1. **hold**: nothing (the hold branch; always forked, the reference).
2. **economy** (`econ.candidates`, `max_moves` 4 + the bank chain + `sell_fund` with `max_sells` 4): farm place, the
   next tier of each farm level both paths, bank chain, withdraw, sell-to-fund; the eco chain at the real quota
   (`econ.eco_chain`, 1 and the full quota as two candidates); the **round-1 opening set**: the pro line's first
   purchase per loadout tower at its book spot (data only; the planner forks them like any candidate).
3. **defence tiers**: every standing non-farm tower's next tier on both paths (`path_chains`, cap = cash + the two
   dearest sales, not cash); pairs of tiers (the same tower's next two, or two towers' next one) when the hold
   branch fails (§3 pruning); the lottery copy's tiers follow the type's pro paths (`loadouts.json main_tiers`,
   the pro data) with no box: the `lottery.stages` box `[[2,3]]` (pro.json 373) blocked Dragon's Breath (path 1
   tier 3, `MonkeyApprentice.upgrades`), it is deleted.
4. **new towers** (`new_tower_chains`, `max_n` 8, chains priced to cash + two dearest sales): each loadout type at
   its best spot (`reactions.placement_candidates`) and at the pro-book mirror spot (`prolines` placements table:
   the spot per tower type / map side, data); tiered on one path to the deepest affordable tier <= 4.
5. **sales and compounds**: sales are funding sets, not subsets: for every purchase pair P (two tiers, a tier + a
   new tower, two new towers) with cost > cash, S(P) = the lowest-value-per-defence towers sold until cash + sales
   >= cost, at most 4 sales (`engine.towers.sell_value`, 0.8 x spent): farms lowest tier first when the hold branch
   dies, else the non-farm lowest tier first, farms last; plus the single dearest sale with each purchase; a sale
   never funds a placement of the sold type (`_sell_rebuys_same_type`) unless the ability cycle (6). Compounds are
   generated on **any failing hold branch** (worst-branch loss > tolerance, §5 (a)), not only a dead one (today:
   sells only under `res.dead`, two-sale sets only under `res.dead`, sales ranked below new towers: all removed,
   V ranks). m21 t26570: "sell two 2-0 farms + Dragon's Breath on two Apprentices" is a row.
6. **ability cycle** (`cycle_candidates`, `max_n` as today): sell + re-place + tier + fire, priced net of the sale.
7. **targeting** (`targeting_candidates`, free, <= 6) and **abilities** (free, ready ones).
8. **powers**: each held defensive power at the fork point and at the first spawn (`_power_actions`), each alone
   and paired with the best tier; the Eco Boost family at `power_use.eco_boost_round` as a candidate, not a rule.
9. **attack** (the lattice `rushes.lattice_for_state` at our cash minus the economy candidate's cost, `order="pro"`):
   the cheapest robust kill, the cheapest fragile kill, the bait plan (`power_bait.classify`), two pressure plans
   (the dearest eco-group stream at the eco quota; the MOAB-class send `minimal_plans` when unlocked), each with and
   without Bloon Boost at the spawn timing (`RushPlan.burst`, lead p50 68 ticks `rush_burst.json boost.lead`);
   the send's effective cost = price + `econ.send_penalty` (the income change x the remaining payouts).

Pruning, in order: affordability; duplicates by action-multiset; dominance (a candidate whose actions are a
superset of a cheaper one with the same purchases minus free actions is kept only when the hold fails); the lottery
second copy (`player._lottery_second_copy`) dropped past `lottery.spend_share`; then the priority order when over
64: hold, economy, tiers, attack, compounds, new towers, cycle, powers, targeting. The position signature for the
cache: `speculate.signature` (round, his board hash, his cash, his lives, our board hash, our cash) extended by our
lives, the hash of the waves in flight / queued on both fields and both powers-left tuples; `same_position` rules per
kind as today; a verdict lives `speculate.*_max_age_ticks`. Speculation (`Speculator`, idle workers, 4 forks/s) pre-forks:
the top 8 candidates of the last decision at the predicted next position, his two cheapest threats, the tier-4 chains.

## 4. His model (module `decision/planner/opponent_branches.py`)

Branches per candidate, each a fork with his scripted responses (the `KillFinder` / `VulnForker` reaction machinery,
`PolicyPlayer`), at most B = 5:

| branch | when | his actions | weight w_b |
|---|---|---|---|
| `none` | always | nothing beyond the sends already queued | 1 - the others (never below 0.2) |
| `observed` | `ResponseProfile` has >= 2 rush windows (600 ticks, cost >= $500; `opponent.py`) | the kinds he showed (`observed_filter`): buys in rush windows, powers used, sells | 0.5 |
| `pro:0` (`pro:1` when K allows) | our candidate sends | `humanreact.response_sets` row of the threat class (RESPONSE_N 4; the first by cash) | the class's catalogue share of its reaction kind (`human_responses.json`), renormalised with `joint` |
| `joint` | our candidate sends or a rush of his is on our field | `robust_sets()[0]`: tower_boost + red_hot_spikes + sell_buy + income (+ abilities / powers) at the class delay (`defender_delay`, dataset p10) | catalogue share |
| `takedown` | a MOAB-class send of ours and his loadout holds a takedown tower | `takedown_sets` | `P_POWER_ANSWER` 0.24 (power_bait.py) |
| `rush` | his cash (bank excluded) pays a plan | his cheapest kill from `upcoming_threat_plans` / the threat lattice at `rush_profile.json rounds[r].cost.p75` | enters L_worst only |

His cash = the observed cash; his bank balances (x-3 / x-4 farms, `BankLedger` on his board) are excluded until a
`WithdrawBank` is seen; his sells: in `observed` only the types he sold; in `joint` the `sell_buy` eco sells as
today; no branch sells what he never showed before two windows. Aggregation (§1.2): our lives = min over the
plausible branches = every branch of the table with w_b > 0 plus `rush`; his lives / economy / defence / powers = the
w_b-weighted mean over the branches that ran (`rush` excluded). A candidate that dies in a plausible branch has
V = 0 and is chosen only when every candidate dies (then the latest death tick, `lethal_fewest`).

## 5. Invariants (module `decision/planner/invariants.py`; outside V, absolute; one log line each)

Tolerance per round: `scan.max_loss` 10 lives (pro.json `scan`; m21 reading "the scan's max_loss 10").

(a) **farms first**: no non-farm placement while our farms < `farm_curve.json rounds[r].farms.p50` or our farm tier
sum < `rounds[r].tiers.p50` (r5: 1 / 2; r9: 2 / 4; r13: 1 / 6; r16: 1 / 8; r19: 1 / 10; r22: 2 / 17; r25: 3 / 28),
unless the hold branch's worst-case loss > 10 in a trusted forecast (the scan's trust rule).
`inv.a: refused <label> $<cost>: farms <f>/<tiers> below pro p50 <F>/<T> at r<r>, hold loses <L> <= 10`
(b) **no churn**: no tier on a tower sold within N = 600 ticks (the pro p50 episode gap 593, §2) and no re-placement
of the same type within 2 x `CYCLE_MAX_SHIFT` of a spot sold within N, unless the ability cycle candidate.
`inv.b: refused <label>: <type> sold t<sold> (<n> ticks ago < 600)`
(c) **MOAB-class send within free cash**: price + `send_penalty` <= cash - the hold branch's survival need (the
cheapest candidate that keeps the worst branch within 10 lives, 0 when hold holds).
`inv.c: refused <plan> $<price>+<penalty> eco > free $<free>`
(d) **powers**: a power candidate is enacted only when V(c) > max V over power-free candidates (the 0.026 logit
already prices it) and no holding purchase costs <= `power_use.purchase_threshold(r, "p75")` (the pros' cash at a
power answer: r6-10 $777, r11-15 $1,454, r16-20 $2,016, r21+ $21,154 `power_use.json defensive.by_category.Tower`).
`inv.d: refused power <name>: <label> $<cost> holds within the pro threshold $<thr>` / `: V <v> <= <v_free> (<label>)`
(e) **upgrades before new towers**: a new non-farm tower only when no affordable upgrade-only candidate (one tier
or a pair, with targeting) keeps the worst branch within 10 lives, and never when our non-farm towers >= the pro
winners' p75 count for the round + 1 lottery copy (dataset, winners: r1 1, r2-4 2, r5-6 3, r7-8 4, r9-15 5, r16-19 6,
r20-23 7, r24 8, r25-26 9, r27-28 10, r29 12, r30 14).
`inv.e: refused new:<type> $<cost>: <up label> holds (<L> lives) / count <n> >= pro p75 <N>+1 at r<r>`
(f) **line source** (owner 2026-11-05): the planner never reads a `players/strategies/*.json`; `plan.line_source`
is `pro:<map>` / `pro:_pool` / `none`; the replay harness asserts it per match.

Enactor guard: every PlaceTower / UpgradeTower / SellTower / SendBloons / ActivatePower the planner emits carries
`plan_token = (decision seq, candidate label, sha1 of the action tuple)[:12]`; `LiveLoop._issue` refuses an action
without a valid token of the current decision: `guard: refused <action> (no plan token)` in the row's notes.

## 6. The replay harness and the acceptance list

`tools/replay_planner.py --session e10_match21_ceramic [--ticks t1,t2] [--budget 320]`: reads the session's
`dec.jsonl.gz` decision records (the real action = the record's `out`), rebuilds the positions with
`trace.position.positions_at(trace, ticks)` in one pass (chunks of 50 ticks, under 60 s each), runs the planner at
every decision tick (the named ticks when `--ticks`), writes `game_data/live_sessions/<s>/replay_planner.md`:

| tick | r | cash | lives | real action | planner choice | V choice / V hold | worst-branch lives (planner / hold) | H | forks | invariants refused |

`tests/decision/_live_positions.py SESSION_FILES` gains m14 `e10_match14_ceramic` btdb_20261105_145045_battle_sands,
m15 `e10_match15_ceramic` …155657_battle_sands, m17 `e10_match17_ceramic` …180624_cards, m18 `e10_match18_ceramic`
…184417_wattle_resorts, m19 `e10_match19_moab` …185204_cards, m20 `e10_match20_ceramic` …192425_farmyard, m21
`e10_match21_ceramic` …203241_supermonkey (`_Arena_m1.btrace`). Acceptance (each a test under 60 s on its position):

| position | what happened | the planner must choose |
|---|---|---|
| m14 t24072 r20 $2,653 | 1xBFB $2,500 x4 "robust", each taken down by his Buccaneer ability | not the BFB: the `takedown` branch holds it and its EV loses $2,500 + ~100 income/round; the 3-0 on farm #1082 outranks it |
| m14 t31475 r23 $1,718 | "0 of 103" to a 1,247-tick window, 3 BFBs crossing | H = T_blimp (~t34700): hold reads dead; a surviving compound (`sell:farm+farm+Chipper 2-4 / Ace 4-2`, analysis l.278) if one exists, else the latest death |
| m15 t36856 r26 $14,264 / t41110 r28 $14,118 | "dead" on natural rounds, 0 lives lost in truth, $25k idle | hold alive; 1xZOMG $9,000 (robust kill, his lives -> 0, V -> 1) above the 4-0 farm; if the engine still reads dead with the real board the harness flags `engine: forecast dead, recorded 0 lost` |
| m18 t7801-t7861 r7 $369 | $450 Engineer need dropped on one holding frame; eco $325 bought; 58 lives lost | the Engineer tier (or the cheapest holder of the worst branch); never eco while the hold branch loses 25 > 10 |
| m19 t7227 r6 $464 | farm 1-0 $400 bought under a failing scan (loses 17), the $500 hold unaffordable for 1,290 ticks | hold (wait: `up:Monkey#239 0->21 $500` at the next payout) or free targeting; not the farm tier |
| m19 t8704 r7 $484 | sell Chipper #492 + new Ace $170 over `up:Bloonc#534 0->10 $250 + tgt` at equal lives | the upgrade + targeting: (e) refuses the new Ace |
| m19 t2686 / t2970 r2 | Ace sold and re-placed twice ($340 burnt) | (b) refuses the re-placement; the Ace's tier |
| m21 t9759 r8 (1/2 vs p50 2/3), t11881 r10 (3/3 vs 2/4), t13735 r13 (3/4 vs 1/6, non-farm 5 >= p75 5) | Apprentice #3, #4, Chipper #2 from meta.json's schedule | (a) / (e) refuse; the farm place / tier |
| m21 t25741 r21 $3,151 | fix `new:Bloonchi $600` against 2xLead+c+r | Dragon's Breath (Apprentice path 1 tier 3, $2,600) on #140: (e) |
| m21 t26570 r22 ~$2,410 | 2xBFBGroup1 on our field, event think "no fix", 141 lives lost | a compound of farm sales (6 x 2-0, $880 each) + one or two Dragon's Breaths whose worst branch survives; the candidate list must contain both DB compounds |

Invariant proof: the harness counts, per match, the real placements the invariants refuse (`inv.a` … `inv.f`) and
asserts zero `inv.f` and zero violations in the planner's own choices; the §3 budget: forks per decision <= 320,
wall per decision reported (p50 / p90), the cache hit rate.

## 7. Implementation order (file-disjoint Opus subagents; tests under 60 s each; link docs/AGENT_RULES.md)

1. `tools/fit_value.py` + `bloonsim/decision/value_fit.json` + `decision/planner/value.py` (`features_at(fork,
   side)`, `logit`, `V`); test: the fit reproduces §1.1 row 3 within 5 % on the committed dataset manifest, V of a
   hand-made outcome set, the survival bound.
2. `decision/planner/candidates.py`: the generators of §3 as pure functions over a `Position`; tests on
   `position("m21:t26570")`: the DB compounds present, chains priced to cash + two sales, no lottery box; on
   `position("m19:t8704")`: the upgrade + targeting row; counts <= 64.
3. `decision/planner/opponent_branches.py`: the table of §4 from `ResponseProfile`, `humanreact`, `KillFinder`
   sets; tests: weights sum, bank exclusion, the observed filter.
4. `decision/planner/invariants.py` + `horizon.py` (§2, §5); tests on the named positions (a)-(f) log lines.
5. `decision/planner/planner.py`: candidates -> branches -> forks on `forkpool` (one `ForkBatch` per decision,
   `prefetch_batches`) -> V -> choice -> `Plan(steps, token)`; `plan:` log lines (candidates, V, choice, refusals).
6. `tools/replay_planner.py` + the SESSION_FILES extension + the acceptance tests of §6 (one test per row).
7. Swap behind `decision.planner_v2` (default on): `player._spend` -> `planner.decide`; `LiveLoop._issue` guard.
   Deleted, not disabled: `actions.py` `PriorityArbiter` / `MarginArbiter` (`_margin`, `_exact`, `_eco_floor`),
   `eco_spend_held`, `threat_reserve_held`, `farm_step_*`, `farm1_*`, `kill_*_reserve`, `econ_rung`, `farm_rung`,
   `bank_rung`, `policy_farm`, `farm_first`, `idle_cash`, `LineStepAction`, `FixAction` classes (hold_by / buy);
   `reactions.ReactionPolicy.decide`'s own buys (the catalogue / `sell_buy_actions` / `placement_candidates` stay as
   generators); `power_bait.consider` (`classify` stays for §4); `lottery.*` knobs except the copy cap; `lines.py`
   `strategy_line` / `with_default_eco` / `LineStep` emission, `prolines.py:594` / `:1100` fallbacks,
   `bloonsim/players/strategies/*.json` (`prolines` / `lines` keep the spot / path lookups); `thinks.run_scan /
   run_threat / run_kill / run_econ` become the planner's fork batches (the `ThreadRunner` stays); ~40 behaviour knobs
   (`scan.*` search knobs, `eco.*` holds, `farm.*`, `econ.margin`, `kill.resend / trust_think / power_bait`).

Owner's check before any real match: the §6 table all green, the invariant counts per match, one headless 8-worker
run (plan §3.3) by the orchestrator only.
