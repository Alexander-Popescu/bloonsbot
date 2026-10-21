# Action-space scoping (2026-10-19): the tooling as parameterizable actions, queries and behaviours

Scope: design only, no implementation. Written against main `bf0ade2` by reading the code; every claim about today's
behaviour cites `file:line`. User direction (verbatim): "Abstract all the tooling into parameterizable actions. The
future is AlphaGo-like training to fine-tune behaviour and link it to the existing tooling, so the tooling must be
fast, responsive to query, and tunable for behaviour, with learnable behaviours that do not require rewriting code."
Division of labour: Fable designs and reviews; Opus 5.5 agents implement in disjoint `act-*` worktree branches under
`docs/AGENT_RULES.md` (unit tests only; no match evaluations; one evaluation per wave by the coordinator).

Companion docs: `docs/decision/DESIGN.md` ("The spend decision", §9), `docs/TRAINING_PLAN_2026-10-19.md` (§1 table,
§7 gaps), `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` §3, `docs/ROADMAP.md` B11 / Phase D. Departures from them: §6.

## 0. Summary

1. The decision layer already has one arbitration point, `SearchPlayer._spend` (`bloonsim/decision/player.py:446-499`),
   with a fixed seven-rung priority (react > fix hold/buy > kill order > save-for-kill > line step > eco above R(t) >
   bananas). Behaviour is spread over ~110 `SearchConfig` fields (`decision/config.py:14-267`), four policy blocks in
   `decision/bounds.json` (`spend_policy`, `power_policy`, `lattice_policy`, `leak_tolerance`, lines 61-85), the eco
   policy and reflexes of `meta.json`, stored lines (`decision/plans/*.json`) and about 60 literals inside the finders
   (§1.3). None of it carries a version, and nothing is persisted per decision.
2. Target: four interfaces behind `_spend`: `MacroAction` (typed, costed, emitted the same way by fork and live),
   `Query` (a fork question with a consumption-counted budget and an anytime result), `Behaviour` (a versioned
   parameter vector plus optional numpy score functions, hashed into every record) and `DecisionLog` / `ForkLog`
   (JSONL per game, the training data). The engine, `rushes.dispatch`, the three verdicts, B4a, the belief interval and
   "every send is a verified fork's plan" stay exact (§2.4).
3. The refactor changes no decision: every branch proves digest equality on the planted boards and on a stored
   decision log replayed through the new objects (§4). Eight branches, ~4 k lines, ~22 agent-days, in three merge waves.

## 1. Inventory of today's tooling

### 1.1 Macro actions the bot emits

SP = `SearchPlayer` (decision player), SBP = `ScriptedBasePlayer` (`br`, planner line player; `player.py:2560-2597`),
SCR = plain `ScriptedPlayer` (meta, exploiter pool). Latency = modelled (ticks) unless stated; wall = measured.

| Action | Emitted at (file:function:line) | Match `Action` and parameters | Fork == live? | Who |
|---|---|---|---|---|
| Kill rush (sends + Bloon Boost + optional eco sells) | `player.py:_kill_orders:2196-2264` from `KillOrder` (`_order_from_plan:2183-2194`) | `SendBloons(bloonset,camo,regrow)` per send at not-before offsets, `ActivatePower(bloon_boost)` at `boost_at`, `SellTower` first for sell-funded kills; rest of the rush reserved (2252-2258) | plan model shared (`rushes.dispatch` `rushes.py:216`), but the live issue path is separate from `KillFinder.run` (`killfinder.py:466-469`) | SP, SBP |
| Reaction (power, targeting, ability, sell+upgrade, emergency buy) | `reactions.py:ReactionPolicy.decide:784-849`, live via `.live` (885-887), called from `player.py:_react:1043-1061`; emitted first in `_spend` (471-474) | `ActivatePower`, `SetTargeting(id, Strong/First)` (`reactions.py:274,419-423`), `UseAbility`, `SellTower`+`UpgradeTower`, `PlaceTower` | **yes**: forks run copies of the same policy (`vulnfinder.py:557-560`); catalogue fixed when built (`reactions.py:12-13`) | SP (SBP only when searching) |
| Fix purchase (defence candidate) | `player.py:_buy_need:2266-2312`; candidates `_defence_candidates:2328-2411` (plan prefixes, one upgrade, new tower at best coverage spot) | `PlaceTower`/`UpgradeTower`, one per decision; held until `needed_by - fix_lead_ticks` (`_fix_step:528-554`) | candidate actions are what the fix search forked (`vulnfinder.py:1333-1334`) | SP (SBP buys at once: `need_at_once`) |
| Line build step | `lines.py:LineMixin._line_step:361-380` -> `scripted.py:_buy_step:1287-1340` | `PlaceTower` (spot from `_choose_spot:1240-1266`: explicit > book slot > `SpotPlanner` > grid), `UpgradeTower`, `SellTower`, `SetTargeting`, `WithdrawBank` by step kind | n/a (no fork) | all |
| Eco send | `lines.py:_line_eco:382-385` -> `scripted.py:_eco_sends:1094-1132` | `SendBloons(bloonset,False,False)`; filter `income_change/cost >= min_eco_per_dollar` (1109-1110); rank by `income_change/occupancy_s` ("throughput", 1118-1122) or `prefer` list | eco stream replayed in threat forks (`vulnfinder.py:277-312`) | all |
| Hold / save (no match action) | `budget.reserve`: fix hold `player.py:542`, save-for-kill 634, R(t) 494, kill pending 495 / 2165-2180, kill-order rest 2258, urgent step `scripted.py:1305,1330`, eco window reserve `lines.py:338` | amount + reason, recorded only in `spend_trace` (509-515) | n/a | SP, SBP |
| Banana collection | `scripted.py:_bananas:1344-1367` | `CollectAt(x,y)` once settled (`settle_px`) or near expiry | n/a | all |
| Scheduled rush / power reflex / alert | `scripted.py:_rush:1138-1200`, `_powers:973-986`, `_update_alert:989-1037` | `SendBloons`, `ActivatePower`, pulled-forward step | no | SCR; SBP reflexes only (`player.py:2576-2584`). Never SP (`player.py:126`) |

Not emitted by any player today: `SetAimPoint`, `HoverCollect`, a targeting mode from `book_sim.json` (nothing reads
`simscore` picks; `maps_ai/book.py:30-41`, `scripted.py:747-749`).

### 1.2 Queries (fork questions)

Costs: a 30 s fork 22-37 ms at park r13, 50-75 ms at r22 on one core (DESIGN "Kill finder" budget table); batch forks
per 0.1 s after C4b: 3.5 / 10.6 / 12.9 (park r13) and 2.6 / 7.3 / 12.3 (park r22) on 0 / 4 / 8 workers
(DESIGN.md:622-631); 16 workers first run 7.5-9.2 (606-615). Think wall, in-process vs 15 workers: kill p50/p95
0.59/0.94 s vs 0.19/0.63 s, threat 0.31/2.58 vs 0.13/0.78 (660-663); with start offsets on 8 workers threat p50 0.65 s,
p95 2.05 s (ROADMAP B9 `dec-robust`). Event re-check ms min/p50/p90/max: 43/159/577/758 in-process vs 24/44/225/361
on 8 workers (DESIGN.md:751-757).

| Query | Entry point | Inputs | Budget (forks / ticks) | Early stop / anytime / cache |
|---|---|---|---|---|
| Lattice (pure) | `rushes.enumerate_sends` 428, `lattice_for_state` 731, `Lattice.plans/minimal_plans/cheap_plans/siblings` 592-697 | round, cash, income, powers, spacing, caps | none; 960 -> 256 plans | memo `_LATTICES` (32), `_STATIC` (64), `_plans_memo` |
| Kill? | `killfinder.find_kill` 786 (`KillFinder.run` 446); from `player.py:_kill_finder_think:975` | belief (`consumer="kill"`), plans, defender model | `kill_finder_forks` 24 / `kill_finder_ticks` 60000, refine 6 | first robust kill stops; cost + subset pruning (0.25 margin); `should_stop`; escalation x2 |
| Kill gate | `killfinder.KillGate.check` 1078; `player.py:_kill_gate_check:898` | lattice factory, cash, eco sell values | none (lattices only) | known-failure memory dropped on `_kill_gate_sig` (874-887) |
| Kill curve K(C) | `player.py:_kill_curve_step:780-872` (find_kill at cash + n x income) | belief, `kill_save_payouts` 2 | `kill_curve_forks` 4, `kill_curve_plans` 6 | first robust; non-kills into the gate memory |
| Held? (periodic / event re-check) | `vulnfinder.find_vulnerabilities` 694; `player.py:_vuln_think:1446-1613` | belief, `opponent_plans` 1395 on `bounds.live_cash`, policy copy, candidates, tolerance | `vuln_forks` 24 x `threat_offset_budget` 2.5 / 60000; `vuln_reaction_pairs` 3 | every plan's no-reaction fork first; incomplete = never safe; offsets after a hold; `should_stop` |
| Fix search | `vulnfinder.fix_with_reactions` 1294 | report, candidates (`fix_candidates` 7) | `vuln_fix_forks` 14 (candidates x `fix_threats` 2) | none |
| Counter-rush survive | `find_vulnerabilities(..., live_armed=True)` via `_vuln_think(survive=True)` 1446 | tolerance = lives - `counter_rush_min_lives` 20 | as threat | applies after `rush_latency_ticks` 12 |
| Race K vs D | `player.py:_race_deaths:1310-1382` (`VulnForker` re-forks) | pending counter, failing survive report | `counter_rush_race_forks` 16 | once per counter-rush |
| Checkpoint judge / R(t) | `vulnfinder.checkpoint_judge` 1435; `checkpoints.reserve_schedule` 240, `reserve_at` 298; `player.py:_checkpoint_think:2453` | belief, plan prefixes, cash model | `checkpoint_vuln_forks` 8 per prefix, `checkpoint_max` 2 | every `checkpoint_period_s` 10 |
| Verdict cache / anytime loop | `verdicts.VerdictCache.select_tasks` 739, `run_tasks` 871; `player.py:_verdict_step:1898` | hard/soft signatures (`verdicts.py:162-228`) | `tick_forks` 2 / `tick_ticks` 12000 | yes: 88 % of decisions have a verdict <= 1 decision old (DESIGN.md:1024-1029); off by default |
| Cash projection (pure) | `bounds.OpponentCashModel.estimate` (bounds.py:128), `live_cash`/`live_regime` | belief, preset | none | per call |
| Spot score | `maps_ai/simscore.py:run_probe` 257, `Evaluator.evaluate` 655 | tower, seq, spot, probe sends, targeting | spots x probes forks, "a few ms" each (docstring 75) | offline only; `book_sim.json` unread by players |
| Line evaluation | `planner.evaluate_lines` / `checkpoint_check` (`planner.py:449-452`) | line, `EvalConfig` (96-146) | `vuln_forks` 128 per checkpoint x 9 checkpoints x 3 kinds | 8-15 lines/min on 8 workers (DESIGN.md:1756-1779) |
| Fork executor | `forkpool.ForkPool.open` 496, `_PoolSession.prefetch/result/results` 375-411, `CycleBudget` 735, `think_order` 767 | `ForkJob` 84-104, `forker_spec` 169 (40-53 KB base) | consumption-counted (identical on any worker count) | one job per idle worker, lookahead = workers (435); no batch parameter; "48" exists only in `bench_forkpool.py boards` (DESIGN.md:602-603) |

### 1.3 Behaviour parameters

Classes: **compute** (budgets, periods, caps: calibrated, never learned), **behaviour** (decides what to do given
verdicts: learnable), **opponent** (fitted from recordings), **exact** (semantics; never a parameter). Status: T =
tunable today (config/JSON), H = hard-coded literal, F = should be a learned function rather than a scalar.

| Group | Parameters (today's location) | Class | Status |
|---|---|---|---|
| Think budgets and cadence | `kill_finder_forks/ticks/plans/refine/pairs`, `vuln_forks/ticks/plans/variants/pairs/reaction_pairs`, `vuln_fix_forks`, `checkpoint_vuln_forks`, `fork_cycle_*`, `tick_forks/ticks`, `kill_period_s` 3, `threat_period_s` 4, `threat_skip_max`, `checkpoint_period_s`, `latency_ticks` 30, `rush_latency_ticks` 12, `fork_workers/lookahead/escalate/priority`, trace caps (`config.py:21-262`) | compute | T |
| Verdict semantics | B1 horizon, unresolved never held/lethal, incomplete report never safe (`vulnfinder.py:1104-1108`), `threat_start_offsets` "0,6,18,36" (`config.py:145`; `find_vulnerabilities` defaults `(0,)` at 705, `checkpoint_judge` defaults all four at 1435: inconsistency), `kill_finder_robust`, escalation | exact | T but must not be learned |
| Spend arbitration | the seven-rung order `_spend:446-499`; `fix_lead_ticks` 12; `defence_order_s` 20; `kill_order_s` 15; `kill_save_payouts` 2 / `kill_curve_plans` 6; `kill_pending_reserve`; eco-hold reasons; `fix_cash_payouts` 2; `fix_plan_discount` 0.5; `fix_max_plan_steps` 3; `fix_candidates` 7 | behaviour | T scalars, order H, **F** (hold-vs-eco value, fix choice) |
| Early defence / counter-rush | `early_defence_round` 15, `counter_rush_race_margin_ticks` 60 (`bounds.json:66-69`), `counter_rush_min_lives` 20, `counter_rush_wait_s` 3 (`config.py:221-237`) | behaviour | T, **F** (race margin should depend on board/latency) |
| Leak tolerance | `leak_tolerance.lives` "0:35,10:15,13:5,22:0" (`bounds.json:62`), parser `config.leak_tolerance:288` | behaviour (user: early leaks fine) | T, F (per round x lives x eco lead) |
| Reaction choice | preference prices: power 10 + rank + scarcity 35, target 1.0, ability 2.0, sell_buy 50 + n, buy 20 + cost/100 + 10 n (`reactions.py:407-454`); arming = most needing plans then cheapest (`vulnfinder.py:1226-1242`); `power_gate`/`power_min_price` 250/`power_price_frac` 0.5/`power_reserve_round` 17/`power_reserve_uses` 2 (`bounds.json:71-80`); `react_gate_frac` 0.5, `react_min_rbe` 60, `react_window_s` 8, `react_trigger` "class", `react_eco_lookback_s` 120, `react_default` ""; target modes `("Strong","First")` H (`reactions.py:274`); RHS at 0.85 of route (`reactions.py:59`) | behaviour | prices H, gates T, **F** (reaction ordering, power shadow price: UNBEATABLE §3.5) |
| Plan ordering (search prior) | `rushes.order_plans:371`, prior = RBE/$ x (1 + 0.25(speed-1)) x sqrt(RBE), x1.15 boosted (`rushes.py:352-353,544`); round-robin over tag sets; `FRACTIONS` (1,.75,.5,1/3,.2), `PAIR_SHARES`, `BOOST_MODES`, `max_sends` 40, `MINIMAL_BLOONS`, `cheap_kills` 4 (`rushes.py:56-63`, `bounds.json:83`) | behaviour (ordering only; the lattice stays complete) | H, **F** (TRAINING_PLAN stage 0) |
| Eco choice | `EcoPolicy` (`scripted.py:127-137`): `choice` throughput, `min_eco_per_dollar` 0.035, `max_sends_per_decision` 5, `start_round`, `max_income`; eco windows + reserves of the `Line` (`lines.py:53-58`) | behaviour | T via line/JSON, **F** (eco for pressure, bank timing: UNBEATABLE §1, §3.3) |
| Line | `Line` steps and windows (`lines.py:62-106`), stored `decision/plans/<map>.json`; `book_slot` placement; planner search space `RESERVES`, `MIN_CASH`, `OPS_*`, mutation literals (`planner.py:74-76, 810-866`), `LineEval.key` (270-274), `ECO_PAYOUTS` 20 | behaviour (searched offline) | T (JSON), search knobs H |
| Placement | book spot per k-th tower (`maps_ai/book.py:210-224`), `SpotPlanner` coverage policy (`scripted.py:1256-1261`), `simscore` weights `W_HELD` 1.0 / `W_CLEAR` 0.25 / `NATURAL_SHARE` 0.5 (`simscore.py:102-128`) | behaviour | H, **F** (spot x targeting rank; D10) |
| Kill-finder defender (model of them) | reactions default `tower_boost,red_hot_spikes,sell_buy,income` (`config.py:99`; module default omits `income`, `killfinder.py:91`), Tower Boost at first spawn + delay (474), RHS timed over the last 15 % (361-371, 480), sells then upgrades +1 tick (486-491), income reaction every 60 ticks (97), option rule up/big/place with 3 lookahead sub-forks (561-578, 649-650), delay quantile 0.1 with fallback table {0.1: 72, 0.5: 297, 0.9: 905} (104-121), `_POWER_RETRIES` 3 | opponent | q T, rules H, F (fitted from recordings; TRAINING_PLAN §3) |
| Opponent cash model | presets `worst_case`/`lenient`/`exact_now` (`bounds.json:13-59`): `rush_income_mult` 4, `bank_frac` 0.6, `slack_frac` 0.15, `income_pos` 0.5, `bank_k` 2 / `bank_k_full` 6 / `bank_min_round` 6, `eco_send_min_ratio` 0.035, `powers` "certain"; `reserve_cap_frac` 0.5 / `reserve_cap_rounds` 1 (ours); `opp_cash_margin` 0.10 / `opp_cash_abs` 100 | opponent (reserve caps: behaviour) | T, `FITTED` subset by `bounds fit` |
| Rush detector | `rush_min_cost` 250, `rush_income_mult` 1.0, `rush_gap_ticks` 180 (`config.py:212-214` = `dataset_tables.py:53-56`) | opponent (definition shared with the dataset) | T |
| Signature buckets | own cash 1.10 (threat skip, `player.py:1645`), 1.15 (kill sig, 1663), opp cash 1.25 (1669, 884), verdict buckets 1.25 / 1.05 (`verdicts.py:87-90,180`), `verdict_ready_slack_s` 5, spend log 1800 ticks (`player.py:436`), 6 s payout fallback (526) | compute | H / T |
| Scripted reflexes (SBP/SCR only) | `PowerPolicy` keep-last TB 14/40, RHS 12/30 insurance [13] (`meta.json:120-121`, `scripted.py:942-945`), `DefencePolicy` alert (`meta.json:122`), rush schedule (113-119), `BananaPolicy` | behaviour of the yardstick, not of SP | T (JSON) |
| Harness | `EvalConfig` / `Jitter` period (4,8), phase, delay (0,12), latency (0,0), SPRT elo0 0 / elo1 50 / alpha, beta 0.05, visibility "memory" (`eval/harness.py:79-117`, `stats.py:109-139`); planner `EvalConfig` (`planner.py:96-146`: checkpoints (4,8,10,12,13,15,18,20,22), probes (13,22,30), `vuln_forks` 128, `cash_source` "model") | compute / evaluation | T |

Inconsistencies found while reading (the refactor must reproduce them first, then fix them as separate commits):
(a) `find_kill` called directly uses `REACTIONS` without `income` and delay 0 (`killfinder.py:91,801`) while the
player passes `income` and the p10 delay; (b) `ReactionConfig` defaults (power gate off, scarcity 0, eco forks off,
`reactions.py:266-295`) differ from the live values applied only through `from_script(live_policy=True)` (304-326);
(c) start-offset defaults differ between `find_vulnerabilities` and `checkpoint_judge` (above); (d) `latency.measure`
passes `executor=` not `fork_executor=` (`latency.py:19-55`), so it may not exercise `forkpool` (unverified).

## 2. Target architecture

### 2.1 Four interfaces behind `_spend`

```
Observation ─> belief / policy memory / detector / cache          (B4a: Observation only; unchanged)
   │
   ├─ Queries   q = Query(kind, params, budget).run(state, executor, should_stop, behaviour)
   │            -> QueryResult(answer, complete, forks, ticks, wall_s, applies_at, fork_records)
   │            kinds: LATTICE, KILL, KILL_CURVE, THREAT, THREAT_EVENT, SURVIVE, RACE, FIX, CHECKPOINT,
   │                   CASH_PROJECTION, SPOT_SCORE, LINE_EVAL           (wrappers over today's functions)
   │
   ├─ Candidates: list[MacroAction] built from the applied results + the line + the eco policy
   │              each: kind, key, params, cost(obs), gate (verdict ref: robust kill / fix holds / line / eco / none)
   │
   ├─ Arbiter    behaviour.arbitrate(features, candidates) -> ordered choices + holds (reserve, reason, until)
   │              v1 = PriorityArbiter: today's seven rungs, digest-equal
   │
   └─ Emit       MacroAction.emit(obs, actuation) -> match Actions   (ScriptedPlayer stays the actuation layer)
        └─ DecisionRecord(features, candidates, choices, holds, behaviour hash, query refs) -> JSONL
```

**`MacroAction`** (`bloonsim/decision/actions.py`, new). Frozen dataclasses with a registry `ACTIONS: dict[kind, type]`:
`SendPlanAction(plan: RushPlan, sells: tuple[int,...], boost_at)` (today `KillOrder`), `ReactionAction(reaction key,
actions)` (today `Reaction`), `FixAction(candidate: DefenceCandidate, needed_by)` (today `FixNeed`), `LineStepAction(i)`,
`EcoSendAction(bloonset)`, `HoldAction(amount, until, reason, source)` (today `budget.reserve` + a string),
`CollectAction(points)`. Common protocol: `key: str`, `cost(obs, knowledge) -> float | None`, `emit(obs, actuation) ->
list[Action]` (actuation = the `ScriptedPlayer` helpers `_issue_send`, `_buy_step`, `_choose_spot`, `_queue_capacity`),
`source` and `gate: GateRef | None` (which verdict licenses it). Fork and live share emission where they share it
today (reactions, candidate actions); `SendPlanAction.emit` and `KillFinder.run`'s send loop both read
`RushPlan.offsets()` (`rushes.py:172-177`), and a test asserts equal purchase ticks on the planted boards.

**`Query`** (`bloonsim/decision/queries.py`, new). `QuerySpec(kind, params: frozen mapping, budget: Budget(forks,
ticks))`, `Query.run(state, spec, *, executor, should_stop, behaviour) -> QueryResult`. Budgets are granted from
`forkpool.CycleBudget` as today (`player.py:998, 1497`); consumption counting is untouched, so results are identical on
any worker count. `anytime=True` queries (THREAT, KILL) accept a `VerdictCache` and return `complete=False` with what
they have; the semantics "incomplete is never safe / never a kill" live in the query, not in the caller. Every
`QueryResult` carries `fork_records: list[ForkRecord]` (schema §2.5) in place of the ad-hoc `kill_trace` /
`vuln_trace` dicts (`player.py:1021-1026, 1561-1569`).

**`Behaviour`** (`bloonsim/decision/behaviour.py`, new). `Behaviour(name, version, params: Mapping[str, scalar], fns:
Mapping[hook, ScoreFn], lines: Mapping[map, line hash], hash)`; loaded from `decision/behaviours/<name>.json` (+ `.npz`
for weights); `hash` = sha256 of the canonical JSON + weight bytes, stamped in every record. `ScoreFn` is numpy-only
float32 (`score(features) -> scores`), with `model_hash`; default implementations reproduce today's rules exactly:

| Hook | Replaces (today) | Features in | Output |
|---|---|---|---|
| `plan_prior` | `rushes.order_plans` formula `rushes.py:352-353` | board + plan encoding (TRAINING_PLAN §5) | order score; coverage floor kept (round-robin over tag sets stays the first slots) |
| `threat_prior` | cost order / `verdicts.order_threats` p_rush | same, opponent side | order score |
| `reaction_price` | `reactions.py:407-454` literals + scarcity | reaction kind, cost, power uses left, round | price |
| `fix_rank` | cost sort + `fix_plan_discount` (`player.py:2407-2411`) | candidate, failing plans, cash, income | rank |
| `eco_choice` | `_eco_sends` throughput ranking (`scripted.py:1118-1122`) | send option, board, opponent loadout, income | score; `min_eco_per_dollar` becomes a param |
| `hold_value` | implicit in rung order (fix hold, save-for-kill, R(t), danger) | kill curve, fix need, R(t), eco forgone, round | value of holding vs eco (arbiter input) |
| `power_value` | keep-last / reserve rule (`bounds.json:76-77`, `reactions.py:363-371,409`) | power, uses left, round, checkpoint reserves | shadow price (UNBEATABLE §3.5) |
| `spot_rank` | book slot / coverage (`scripted.py:1256`) | tower, step, candidate spot, targeting, simscore terms | rank |
| `line_proposal` | `planner.mutate` op choice (`planner.py:810-866`) | line, map, last eval key | op distribution (offline only) |

The **arbiter** is one more hook: `arbitrate(features, candidates) -> (choices, holds)`. v1 `PriorityArbiter` is the
rung order with today's conditions; later arbiters may reorder only within what the gates allow (§2.4).

**Where today's sources go** (one versioned object per match, immutable during it):

| Today | Becomes |
|---|---|
| `SearchConfig` compute fields | `ComputeConfig` (same dataclass, same presets; names unchanged) |
| `SearchConfig` behaviour fields (`kill_save_payouts`, `kill_curve_plans`, `fix_*`, `defence_order_s`, `kill_order_s`, `counter_rush_*`, `early_defence_round`, `react_*` gates, `leak_tolerance_lives`, `kill_defender_delay_q`) | `Behaviour.params`; `SearchConfig` keeps them as pass-through aliases so `preset("default,kill_save_payouts=0")` and `--ablate` keep working |
| `bounds.json` `spend_policy`, `power_policy`, `lattice_policy`, `leak_tolerance` | `decision/behaviours/default.json` (`bounds.json` keeps `presets` + `fit`: the opponent model) |
| `meta.json` eco policy; reflexes | `EcoPolicy` params in the behaviour; reflexes stay the yardstick's (`ScriptedBasePlayer`), out of the decision player's behaviour |
| `decision/plans/<map>.json` | unchanged files, referenced by hash in `Behaviour.lines` |
| hard-coded literals of §1.3 | `Behaviour.params` with their current values (`plan_prior.speed_w` 0.25, `reaction_price.power` 10, ...) |
| `OpponentPriors`, cash presets, defender table | `OpponentModel` (`bounds.py` + priors), referenced by hash in the record; not part of the behaviour |

### 2.2 Query API shape and latency targets

Per decision: 0.1 s wall (6 ticks) in the live loop; deadlines through `should_stop` as today (`live/loop.py:211-279`).
Targets per query (wall, planted B3 boards + park r22, measured by the new `tools/bench_queries.py`, not by matches):

| Query | Today (p50 / p95) | Target 8 workers | Target 16 workers |
|---|---|---|---|
| LATTICE (cached) | 12-16 ms Python per think decision incl. two-horizon lattices (DESIGN.md:1239-1241) | <= 1 ms / 3 ms | same |
| CASH_PROJECTION | per call, unmeasured | <= 0.1 ms | same |
| KILL (24 forks) | 0.19 / 0.63 s on 15 workers | 0.15 / 0.40 s | 0.10 / 0.30 s |
| THREAT (24 x 2.5 forks, 4 offsets) | 0.65 / 2.05 s on 8 workers | 0.30 / 1.0 s | 0.20 / 0.60 s |
| THREAT_EVENT (re-check) | 44 / 225 ms on 8 workers | 40 / 150 ms | 30 / 100 ms |
| anytime step (2 forks) | act wall 51-85 ms p50 with the cache (DESIGN.md:1047) | <= 50 / 100 ms | same |
| decision without a think | 12-22 ms Python | <= 5 / 10 ms | same |

### 2.3 Determinism and logging rules

Decisions depend on (Observation, belief, Behaviour hash, ComputeConfig, seed): no wall time (deadlines only cut
budgets, which the record notes as `stopped_by_deadline`), consumption-counted budgets, float32 numpy inference, no
`random`/`time` in the decision path except the existing wall-time reporting (`player.py:342`). A test runs the same
planted decision with 0 and 8 workers and in two processes and compares `DecisionRecord`s field by field.

### 2.4 What stays exact (and where the exact/learnable split is relaxed)

Exact, never a behaviour parameter: the engine; `rushes.dispatch`; the lattice's completeness up to `max_plans` (a
prior reorders, the coverage floor stays); the verdicts kill / held / unresolved and their rules (B1 horizon, unresolved
never held or lethal, incomplete report never safe, start offsets, robust = survives the joint reactions); fork == live
reaction execution (`ReactionPolicy.decide`); the belief interval and send inference; B4a; budgets counted on
consumption; **the gates**: a `SendPlanAction` needs a robust kill verdict of this state (or the counter-rush / race
rules), a `FixAction` needs a fork in which it holds, a `ReactionAction` is the policy's, eco is only emitted when no
hold applies. A learned arbiter chooses *among gated candidates* and sets holds; it cannot create an ungated action,
skip a due think, lower a budget or read the match.

Relaxed against `TRAINING_PLAN` §1 (which allowed learning only search order and opponent likelihood): the leak
tolerance table, the spend order and holds (bank / save / fix timing), eco choice, power timing (shadow price),
reaction choice among holding sets, placement and the line are **behaviour**: set by data offline (search, evolution,
RL or a net), versioned, fixed for a match. Reasons: the user widened "learnable" to behaviours; these are exactly the
choices humans make better than the fixed rules (UNBEATABLE §1 "what a top human does"); none of them touches a verdict.
Two hard caps remain outside the learnable domain: the tolerance from round 22 is 0 (a MOAB-class leak is a loss) and
a verdict's budget is compute.

### 2.5 Data schemas (JSONL, one file per game per player; gzip optional)

`DecisionRecord` (one per decision that thought, held or bought; cheap decisions may be sampled):

| Field | Content |
|---|---|
| `ids` | `match_id`, `decision_id` (tick-based), `player`, `side`, `map`, `seed` |
| `versions` | `behaviour_hash`, `compute_hash` (SearchConfig), `opponent_model_hash` (bounds presets + priors), `engine` (`BUILD_INFO` + `semantics-v1`), `code_commit` |
| `state` | `tick`, `round`, `phase`, `next_round_in`; ours: `cash`, `income`, `lives`, `powers` (uses, ready_in), `queue_len`, `board` (type, p1, p2, x, y, targeting); theirs: `lives`, `cash_est` (`CashEstimate`: cash, lo, hi, income, regime, source), `powers`, `board`; `own_field_sends` last 8 s; `waves_recent_classes` |
| `thinks` | per query run this decision: `kind`, `query_id`, `forks`, `ticks`, `wall_ms`, `complete`, `stopped_by_deadline`, `applies_at`, `answer` (verdict / best plan key / armed set key / fix label / curve levels) |
| `candidates` | list of `{kind, key, cost, source, gate: {kind, query_id, verdict}, score, rank}` |
| `choices` | emitted `{kind, key, cost, actions: [class names]}` and `holds` `{amount, until, reason, source}` |
| `status` | `threat_status`, `kill_hot`, `responding`, `danger_until`, `need` (label, needed_by, state), `kill_hold`, `kill_pending`, `counter` (mode) |
| `latency` | `act_wall_ms`, live only: capture-to-issue ms (`LatencyLog` fields, `live/loop.py:58-87`) |

`ForkRecord` (one per fork, from every query; batch forker and in-match alike):

| Field | Content |
|---|---|
| `ids` | `fork_id`, `query_id`, `decision_id` or `position_id`, `role` (kill / curve / threat / event / survive / race / fix / checkpoint / loop / batch / spot / line) |
| `versions` | as above + `base_state_hash` (`Sim.state_hash`) |
| `question` | `side`, `plan` (key + `RushPlan` fields: composition, cost, rbe, spacing, boost, level, fraction, purchase_ticks), `reaction_set` key, `start_offset`, `attacker_cash`, `tolerance`, `allowance`, `defender_model` (delay, places, forks), `end_tick`, `escalated` |
| `answer` | `verdict`, `lives_before`, `lives_lost` / `lives_taken`, `leak_tick`, `death_tick`, `end_tick`, `ticks`, `resolved`, `pruned` (inferred, not forked), `source` (think / loop / batch), `bought`, `rejected`, `reactions` fired (tick, key), `wall_ms`, `worker` |
| `order` | `prior_rank`, `prior_score`, `model_hash` (which hook ordered it) |

`PositionRecord` (batch forker input): `map`, `side`, `MatchJob` config, action stream or `(match_id, tick)`, `tick`,
belief snapshot blob (`forker_spec`), `behaviour_hash` of the player that reached it.

## 3. Speed and responsiveness

Where the per-decision Python goes (DESIGN.md:1231-1284, 8 workers): 18-22 ms before / 12-16 ms after the last fix on a
think decision, attributed to the finders' own logic, the kill gate's lattices at two horizons (`player.py:917-928`) and
the reaction catalogue; belief clone 0.55 ms, `prepare_fork` 0.7-0.9 ms, fork setup ~2.5 ms; base pickle 1.5-2.1 ms +
unpickle 1.4-1.8 ms per think (636-643). With the anytime loop act wall is p50 51-85 ms, p90 220-405 ms (1047).

| Item | Change | Expected gain | Measured by |
|---|---|---|---|
| Lattice | one lattice per decision keyed by (round, cash 1 % bucket, income, powers, horizon), re-priced incrementally; the gate's second horizon derived from the first (`cash_available` only); candidate for C++ (`enumerate_sends` over the quote table) if the cache misses > 20 % of decisions | 5-10 ms per think decision | `bench_queries.py lattice` |
| Reaction catalogue | cache by (own board key, powers, cash bucket); rebuild only on a hard-signature change (reuse `verdicts.threat_signature` hard fields) | 2-5 ms | same |
| Signatures | compute from the native Observation once per decision and share between kill gate, threat skip, verdict cache (`player.py:874, 1636, 1654, 1768`) | 1-2 ms | same |
| Base transfer | one base per decision cycle, not per think (both finders and the loop fork the same belief state; today `_belief()` is called per think: `player.py:735, 1469, 1934`) | 2-4 ms per cycle on the pool | `PoolStats.base_sends` |
| Batch forker | `match/forks.py run_forks(positions, specs, workers, batch=48)`: each worker message carries up to 48 `ForkJob`s for one base (amortises the 40-53 KB base and the pipe round trip); same `run_job` code path (`forkpool.py:116-125`); outputs `ForkRecord`s | 60-90 forks/s today (TRAINING_PLAN data table) -> target >= 150 forks/s at r13 on 16 workers | `tools/batch_forks.py --bench` |
| Fork == live send path | `SendPlanAction.emit` shares the schedule with `KillFinder.run` | correctness, no speed | planted-board tick equality |

Measurable target: decision without a think <= 5 ms p50 at park r22; think decisions' Python overhead <= 8 ms; the
anytime step (2 forks) inside 0.1 s p50 on 8 workers; targets of §2.2 per query. All on bench boards (AGENT_RULES §1).

## 4. Migration plan: disjoint `act-*` branches for Opus 5.5 implementers

Rules for every branch: `docs/AGENT_RULES.md` (unit tests and the non-slow `tests/decision tests/conformance` run only;
no match evaluations, no plan searches; at most one 8-game smoke if the prompt says so); the refactor changes no
decision; `bloonsim/cpp/` untouched; B4a static audit passes. File ownership is exclusive; `player.py` is split by
method groups (named below) and branches rebase on `act-log` first.

| Branch | Owns | Delivers | Acceptance tests (unit) | Size | Depends on |
|---|---|---|---|---|---|
| `act-log` (**done 2026-10-21**: `declog.py`, `tools/replay_decisions.py`, five fixtures, `test_declog.py`; DESIGN "Decision and fork logs"; log overhead 0.24 % on `b3:base`; open: fix-search / loop forks await `act-queries`. **`act-candidates` (2026-10-21)**: the persisted record now carries the arbiter's `candidates` (with gates, score, rank), `choices.emitted` with every action's gate, the `HoldAction` rows as `choices.holds` and the player's own option rows as `options` (goals 1 and 2 of §5); the five fixtures re-recorded, only those four paths moved) | new `decision/declog.py`; `player.py` trace-append sites only (`_trace_spend` 501-515, `kill_trace` appends 850-852 / 1023-1026, `vuln_trace` 1364-1366 / 1566-1569, `ThinkRecord` 88-97, `rush_events`); `eval/players.py` `Recorder` (45-78) writes `<out>/<game>.decisions.jsonl` when `EvalConfig.log_dir` is set; `tools/replay_decisions.py` (reads a log, re-runs the planted position through `act`, diffs records) | `DecisionRecord`, `ForkRecord`, `PositionRecord` (§2.5), writer/reader, version stamps; `tests/decision/fixtures/decisions_*.jsonl` recorded on the B3 boards and the `test_spend.py` boards (the replay oracle every later branch uses) | `test_declog.py`: schema round-trip; every existing `kill_trace`/`vuln_trace` key present in `ForkRecord`; replay of the fixtures reproduces them byte-equal; 0 vs 8 workers equal | 450-600 lines, 2-3 days | none (merge first) |
| `act-queries` | new `decision/queries.py`; `player.py` think group (`_think`, `_threat_step`, `_kill_step`, `_kill_curve_step`, `_kill_gate_check`, `_kill_finder_think`, `_vuln_think`, `_race_deaths`, `_checkpoint_think`, `_verdict_step`); `tools/bench_queries.py` (+ `latency.py` fixed to `fork_executor=`) | `QuerySpec`/`QueryResult`, one wrapper per kind of §1.2, anytime flag, deadline reporting; the kill-finder default reactions and offsets inconsistencies documented (not changed) | `test_queries.py`: each wrapper's answer == the direct function's on the planted boards; `fork_records` == fixtures; `test_spend.py`, `test_vulnfinder.py`, `test_killfinder.py`, `test_trigger.py`, `test_verdicts.py` unchanged; replay fixtures equal | 500-700, 3 days | act-log |
| | **Status 2026-10-21: implemented** (DESIGN.md "Queries"): `queries.py` with the 12 kinds of §2.1 plus `ANYTIME` (the loop's tick), `ForkRecord` as a local dataclass of the §2.5 groups until `act-log` lands, `QuerySpec.rng_samples` (the flip-rate decision: K-fork vote on the gate verdicts, default 1 = main), the think group routed through `Query.run`, `latency.make_player` fixed (§1.3 (d) verified: the tool measured in-process thinks), `tools/bench_queries.py` and the §2.2 table in DESIGN. Not done: `fork_records == fixtures` and the replay check (no `act-log` fixtures at this commit); `SearchConfig.rng_samples` (act-behaviour's config split). | | | | |
| `act-actions` **(implemented 2026-10-21, branch `act-actions` on main `80455c9`)** | new `decision/actions.py`; `player.py` spend group (`_spend`, `_fix_step`, `_set_need`, `_buy_need`, `_save_for_kill`, `_kill_orders`, `_order_from_plan`, `_start_kill`, `_kill_pending_*`, `KillOrder`, `FixNeed`); `lines.py` `_line_step`/`_line_eco` wrappers | `MacroAction` registry, `Candidates`, `PriorityArbiter` (today's rungs), `HoldAction` with reasons, emission through the existing `ScriptedPlayer` helpers; `DecisionRecord.candidates/choices` filled (`SearchPlayer.spend_records` rows until `act-log`'s types land; option start / end rows in `SearchPlayer.option_log`) | `test_actions.py`: candidates listed and gated on the planted boards; emitted match actions identical to main on every `tests/decision` headless match (digests: `fixtures/actions_digests.json`, five matches incl. `br` and `planner`); `SendPlanAction` purchase ticks == `KillFinder.run` schedule; replay fixtures equal (pending the `act-log` merge) | 550-750, 3-4 days | act-log (parallel with act-queries; different method groups) |
| `act-behaviour` **(implemented 2026-10-21 on main `ab89424`; DESIGN.md "Behaviour")** | new `decision/behaviour.py`, `decision/behaviours/default.json` (+ `test_alt.json` / `.npz`); `config.py` (aliases, `behaviour`, `b:` overrides, `rng_samples`; `pool` = 5), `bounds.py` / `bounds.json` (the four policy blocks moved to the behaviour; `load_bounds` serves them), `rushes.py` `Lattice(prior=)` (the `plan_prior` hook: `RushPlan.prior` under the coverage floor), `reactions.py` `ReactionConfig.price_*` + `power_price` + `power_policy(behaviour)`, `scripted.py` `_eco_sends` / `_choose_spot` / `_book_targeting_pending`, `maps_ai/book.py` `assign_targeting`, `player.py` (construction with `behaviour=`, `_query` stamp + prior, `_spend_policy`, `_tolerance`, `_make_reaction_policy`, `_defence_candidates` sort, `_vc_threat_lattice`, logger), `declog.versions(behaviour=)`, `decider.py` (`Decider.behaviour` resolved to the real `Behaviour` and built into the player), `vulnfinder.opponent_plans(prior=)`, `queries` `_LATTICE_KW` / `_OPP_KW` | `Behaviour`, `ScoreFn` / `LinearScoreFn`, `PlanPrior`, `CheapPrior` for the nine hooks + `arbiter()`, hash stamping in fork and decision records, JSON / npz loading, `behaviour_for` / `apply_behaviour` aliases | `test_behaviour.py` (16 tests): default hash pinned (`d67d84f9...5989`); aliases = `SearchConfig` defaults; `bounds.json` opponent-only; `test_alt` changes plan / threat order, prices, eco, fix order, spots + targeting with the kill verdict, the threat verdicts and the spend gates unchanged; two-process equality; the static rule. Existing suites and `actions_digests.json` unchanged. Open: `hold_value` / `line_proposal` are declared with today's defaults and read by no decision path yet (the priority arbiter and the planner search are not parameterised by them); `--behaviour` on the tools is `act-eval`'s | 650-900, 4 days | act-actions, act-queries |
| `act-batch` | new `match/forks.py`, `decision/positions.py`, `tools/batch_forks.py` | `run_forks(positions, specs, workers, batch=48) -> ForkRecord` JSONL on the spawn pool (`forkpool` worker protocol extended with a batched job message); position sampler by round bucket from `MatchJob` action streams | `test_batch_forks.py`: 2 positions x 4 plans x 2 reaction sets inline == pool == in-match `find_kill` verdicts; records validate; throughput printed, not asserted | 500-700, 3 days | act-log, act-queries |
| | **Status 2026-10-21: implemented** (DESIGN.md "Batch forker and positions"): `forkpool.ForkBatch` (`prefetch_batches` / `results_batched`, one `("batch", seq, key, blob)` message per 48 jobs, the per-job path untouched), `decision/positions.py` (streams from `pool.run_matches`, the round-bucket sampler, replay-to-tick inline and on a spawn pool), `match/forks.py` (`KillSpec` / `VulnSpec` units in phases, the finders' own jobs: baseline, leak hints, M1 allowances, the frozen-defender cap; `declog.ForkRecord` output with `role` "batch"), `tools/batch_forks.py record / sample / label / bench` (`--exhaustive`). Equality: inline == 3 workers == `find_kill` / `find_vulnerabilities` on 2 positions x 4 plans x 2 sets (36 forks). Throughput (the branch's one 1 000-position run, 16 workers, 8 plans x 3 sets, both lattices): 32 902 forks in 456 s = 72.2 forks/s with the workers 9 % busy (the first scheduler serialised the units' second phases); mean fork cost in the workers 14.6 ms at r13 (16-worker capacity ~1 100 forks/s), 21 ms over rounds 5-30; the scheduler was replaced by an event loop (equality tests unchanged; a 16-position smoke on 8 workers: 333 forks/s at r13) and the 16-worker re-measurement at 1 000 positions is the coordinator's (expected >= 150 forks/s; not claimed). **Coordinator rerun on the merged main (2026-10-21): 33 084 forks on 1 000 regenerated positions in 62.0 s = 534 forks/s on 16 workers, 92 % busy; target met** (`results/batch_forks_meta256.md`). Follow-up on main: the sampler draws from `numpy.random.SeedSequence` (the conformance rule forbids `random`), `match/forks.py` on the wall-clock allow list. | | | | |
| `act-fast` | `rushes.py` caches (`_LATTICES`, warm), `reactions.py` catalogue cache, `player.py` signature helpers (`_kill_gate_sig`, `_skip_threat`, `_kill_signature`, `_verdict_sigs`), `_belief` reuse per cycle; `tools/bench_decision.py` | the four items of §3 (lattice, catalogue, signatures, one base per cycle) | `test_fast.py`: cached lattice plans == fresh; catalogue == fresh after every planted board change; replay fixtures equal; bench numbers in the report (p50/p95 before and after on the B3 boards) | 400-600, 3 days | act-queries |
| | **Status 2026-10-21: implemented, targets partly met** (DESIGN.md "Per-decision overhead" / "As of `act-fast`"): `Lattice.derive` (the gate's second horizon and the curve's levels from the first lattice) + the cross-decision plan cache `rushes._PLANS` (the previous enumeration shifted by the tick delta under exact guards), `reactions.reaction_catalogue_cached` (exact key: round, lives, cash, powers, towers, candidates, config / game data by identity), `verdicts.ObsKeys` + `SearchPlayer._obs_keys` (the Observation parts of the four signatures once per decision), `_belief_memo` (one belief per consumer per `act`); `tools/bench_decision.py` (moving matches, plain / loop / think classification, per-item probes); `tests/decision/test_fast.py` (12 tests: every cache == fresh, signatures == main's per-call code, one belief per cycle with identical traces and digest, `actions_digests.json` unchanged). Measured: no decision changed (replay fixtures byte-equal, digests equal); the no-think decision 0.12-0.18 ms p50 (target 5); the anytime step 94-97 ms p50 on 8 workers (`farms` 103; target 100); the think decision's Python unchanged within noise (10-20 ms in-process on the B3 boards, 6 ms at Park r22; target 8) because the plan cache never hits for our own kill lattice in play (the ecoing player changes the inputs a schedule depends on) and the base sends stay at 16-19 per think on the pool: one base per cycle needs a worker-side recipe (`forkpool` protocol, `act-batch`) and the kill lattice a C++ `enumerate_sends`. Open: those two, and the baseline run's lattice attribution (see DESIGN's measurement notes). | | | | |
| `act-live` **(implemented 2026-10-21, branch `act-live` on `2843d47`; DESIGN "One Decider for harness and live")** | new `decision/decider.py`; `eval/players.py` `build_inner` (248-274); `live/loop.py` `make_search_player` (395-415), `warm_up` wiring | one `Decider(behaviour, compute, opponent_model, executor, log_sink)` constructed identically by harness and live loop; live `LatencyLog` rows carry `decision_id`; `warm_up` called before the clock | existing live tests (`DryRunActuator.sequence` determinism) unchanged; harness and `run_trace` on a recorded feed produce equal `DecisionRecord`s for the same frames; replay fixtures equal | 300-450, 2 days | act-log, act-actions |
| | **Status 2026-10-21: done.** `Decider.from_preset(...).build(gd)` is the one construction path (`build_inner` kind `search`; `make_search_player` with `shared=False` behind `DeadlineForks`); `hashes` (behaviour / compute / opponent model / `decider_hash`) merged into every record's `versions` through `SearchPlayer.log_versions`; `behaviour` was opaque (`.hash`) until `act-behaviour`, which makes `Decider.behaviour` the real `Behaviour` (None -> `behaviour_for(compute)`, a name -> that file, built into the player; `tests/live/test_decider.py` asserts the stamped hash is `Behaviour.hash`); `LatencyLog` rows carry `decision_id` + `decision_logged`; `LiveLoop.run` warms the player up before `t_start`; `run_trace --decision-log`. `tests/live/test_decider.py`: the synthetic feed through the loop and through the harness-built player: 93 decisions, 92 decision records, 21 fork records, 0 differences; `test_loop.py` unchanged. Fixed on the way: `_note` raised on the decision player since `act-log`; the live record left out early-submitted reactions. Open: a `ReplayFeed`-driven headless match (the test drives the harness player at the loop's decision ticks). | | | | |
| `act-eval` | `eval/harness.py` (`EvalConfig.behaviour`, `log_dir`, stamps), `tools/evaluate.py` / `diagnose_*.py` `--behaviour`, `--ablate "b:<param>=<v>"`; `tools/replay_decisions.py --compare A B` | behaviour selectable per bot spec (`search:anytime@<behaviour>`), hashes in every record and summary, position-set comparison of two behaviours without matches (candidate/choice diffs) | `test_evaluate.py` extended: spec parsing, stamps present, ablation of a behaviour param pairs games as today; no evaluation run | 300-400, 2 days | act-behaviour, act-log |
| | **Status 2026-10-21: implemented** (DESIGN.md "Harness, registry and analysis table"): `search[:preset]@<behaviour>` (parsed into the preset's `behaviour=`), `EvalConfig.behaviour` / `--behaviour` on `evaluate.py`, `diagnose_game.py`, `diagnose_batch.py`, `--ablate "b:<param>=<v>"` (alias names accepted) pairing as before; `versions` in every summary (behaviour name / hash / champion id, compute, opponent model, decider, engine, commit) and in every game record (the bot's hashes as it played, incl. the jittered delay); champion registry `decision/champions.json` + `champions.py` (champion 0 = main `e3d526a`'s default; `Decider.hashes["champion_id"]`); `tools/analysis_table.py` (FEATURE_QUEUE §3 rows from a decision log); `replay_decisions.py --compare-behaviours A B --positions ...` (candidate / choice / status / fork-order / verdict diffs per position). Open: `DecisionRecord.candidates` still `[]` in the log (the comparison reads `spend_records` from the players it plays). | | | | |

Merge order: wave 1 `act-log`; wave 2 `act-queries` + `act-actions` (parallel, then one rebase); wave 3
`act-behaviour`; wave 4 `act-batch`, `act-fast`, `act-live`, `act-eval` (parallel). After wave 4 the coordinator runs
the wave's single evaluation (`search` vs `br`, paired with main `bf0ade2` on the same seeds) to confirm the refactor
is a no-op in play. Total ~3.6-5.1 k lines incl. tests, ~22 agent-days.

## 5. Goals

Goal: Every decision and every fork of the decision player is persisted as versioned training data.
Done when: a `search` vs `br` game under `--log-dir` writes `DecisionRecord` / `ForkRecord` JSONL with behaviour,
compute, opponent-model and engine hashes, and `tools/replay_decisions.py` reproduces the fixtures byte-equal on 0 and
8 workers. Owner: Opus implements / Fable designs-reviews. Depends on: `act-log`.

Goal: The spend decision chooses among typed, gated `MacroAction` candidates through an arbiter, with no change of play.
Done when: all `tests/decision` headless matches and the replay fixtures are digest-equal to main `bf0ade2` with
`PriorityArbiter`, and every emitted action in a record carries its gate (verdict reference). Owner: Opus implements /
Fable designs-reviews. Depends on: `act-actions`, `act-queries`.

Goal: Behaviour is a versioned data object (parameters + optional numpy functions), set without code changes.
Done when: `decision/behaviours/default.json` reproduces main's decisions (hash-pinned test), a second behaviour file
changes plan order / eco choice / reaction prices on the planted boards with no verdict change, and `preset()` /
`--ablate` keep working through aliases. Owner: Opus implements / Fable designs-reviews. Depends on: `act-behaviour`.

Goal: Queries are fast and measurable: per-decision Python overhead and per-query p50/p95 are tracked on bench boards.
Done when: `tools/bench_queries.py` and `tools/bench_decision.py` print p50/p95 per query kind on the B3 boards and
park r22, the decision-without-think overhead is <= 5 ms p50 and the anytime step fits 0.1 s p50 on 8 workers, with
numbers recorded in DESIGN. Owner: Opus implements / Fable designs-reviews. Depends on: `act-fast`, `act-queries`.

Goal: The batch forker labels stored positions at pool scale with the same `ForkRecord` schema as play.
Done when: `run_forks` on 2 positions x 8 plans x 3 reaction sets equals the in-match finders' verdicts inline and on
the pool, and a 1,000-position run's throughput is reported (target >= 150 forks/s at r13 on 16 workers). Owner: Opus
implements / Fable designs-reviews. Depends on: `act-batch`.

Goal: Harness and live loop drive one `Decider` with one log.
Done when: the same recorded feed replayed through `live/loop.py run_trace` and through the harness yields equal
`DecisionRecord`s per frame, and live latency rows reference decision ids. Owner: Opus implements / Fable
designs-reviews. Depends on: `act-live`, `act-eval`.

## 6. Where this departs from existing docs

- `TRAINING_PLAN` §1 "Learnable vs exact": learnable widens from search order + opponent likelihood to the behaviours of
  §2.4 (tolerance table, holds, eco choice, power timing, reaction choice, placement, line); the user widened the goal.
- `TRAINING_PLAN` §1 rules: "a prior may not raise a tolerance" becomes "a behaviour sets the tolerance offline, fixed
  per match, capped at 0 from round 22"; "skip a think / lower a budget / unresolved" rules unchanged.
- `TRAINING_PLAN` §7 "Fork-log format": extended to a decision log (features, candidates, choices, holds), since the
  arbiter, not only the ordering, is to be trained; the "champion registry" becomes behaviour hash + line hashes.
- `DESIGN` "The spend decision": the seven rungs become the default arbiter of a candidate list; order and conditions
  unchanged in v1, no longer the only possible arbiter.
- `DESIGN` §9 / `bounds.json`: the file splits; policy blocks move to the behaviour file, presets + fit stay (opponent).
- `config.py` docstring "every number here is a tuning parameter": split into compute (budgets) and behaviour
  (decisions); only the latter is learnable.
- `UNBEATABLE` §3.3 "exact arithmetic, no learning" for banking: the arithmetic (`latest_safe_buy`, `max_cash_at`) stays
  exact as features; when to bank is the arbiter's (learnable) choice among gated holds.
- `ROADMAP` B11 "every tick logs which of the three fired and why": satisfied by `DecisionRecord`; B11's "scripted
  reflex layer leaves the decision path" is already true for `SearchPlayer` (`player.py:24-27,126`) and is kept.
- `FEATURE_QUEUE` §3 table and §5 targeting modes: the analysis table reads `DecisionRecord`; `spot_rank` is the hook
  through which `book_sim.json` picks (unread today) reach play.
