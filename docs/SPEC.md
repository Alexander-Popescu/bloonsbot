# SPEC: the interface contract of PLAN.md §3-§5 (2026-11-06)

What four implementation agents (W1+W4, W2+W8, W3, W5-W7+W9) code against without talking to each other. Every
signature in §1 is copied from the code at `path:line`; §2 defines the new modules; §3 the conventions. PLAN.md is
the why; this file is the what. Where the existing code does not support a PLAN item as written, the item says so
("deviation") and gives the nearest buildable form.

Recipe being encoded (PLAN §1, §3): script-space search (candidates expose choice points, 5-15 per decision, the
search decides); BOSS-style bounded enumeration of economy schedules with a survivability check per payout; K
replay-fitted defender types with latency distributions and a tempered Bayesian belief; score = belief-weighted
expectation + p_inf x worst case; regret matching at the root; calibrated fork outcomes.

---

## 1. Existing APIs the new code calls

### 1.1 Engine state, actions, ids

* `MatchState` (`bloonsim/match/state.py:117`): `players: list[PlayerState]` (`cash: float`, `income: float`,
  `lives: int`, `income_timer: float`, `powers: list[PowerTrackerState(power, max_uses, uses, elapsed)]`,
  `synced_opponent_cash/income/lives`, `game_over`), `sides: list[SideState]` (`towers: dict[int, TowerState]`,
  `spawner.send_queue`, `round.round`, `map_name`, `map_side`), `tick`, `round: RoundState(current, timers,
  round_seed, round_rng)`, `network: list[NetMessage]`, `result: MatchResult | None`. Clone with
  `snapshot.clone_state(state, *, drop_events=False)` (`match/snapshot.py:32`).
* Actions (`bloonsim/match/actions.py`): `PlaceTower(tower, x, y)` :16, `UpgradeTower(tower_id, path, rng_state=None)`
  :23, `SellTower(tower_id)` :36, `SetTargeting(tower_id, mode)` :42, `UseAbility(tower_id, slot=None,
  target_tower_id=None)` :56, `SendBloons(bloonset, camo=False, regrow=False)` :73, `ActivatePower(power, x=None,
  y=None, target_tower_id=None)` :80, `CollectAt(x, y)` :88, `WithdrawBank(tower_id)` :107, mirror inputs
  `HostStartRound(round)` :144, `HostRoundScheduled(round=0, threshold=None)` :156, `SetLives(lives)` :173,
  `SetCash(cash, income=None)` :183. `RejectReason` enum :223. `ActionResult(tick, player, seq, action, accepted,
  reason, info)` :261. Coordinates are side-local px of the acting player's side, 240 x 320 (:3).
* Ids: engine tower ids are `TowerState.id` ints (`TowerView.id`); dataset inputs use placement ordinals
  `-(k+1)` (`trace/inputs.py:65`, `ordinal_ref` / `ref_ordinal`); the live importer maps game ids to engine ids
  (`live/importer.py`, `Importer.tower_ids`). Tower types are `gd.towers` keys (`BananaFarm`, `DartMonkey`,
  `MonkeyApprentice`, `Bloonchipper`, `MonkeyAce`, ...; eco types `sells.ECO_TOWERS = ("BananaFarm",
  "MonkeyBank")` `economy/sells.py:19`). Sends are bloonset names (`RedGroup1` .. `ZOMGGroup1`,
  `replay/format.BLOONSETS`); a send variant key is `bloonset + "+c" + "+r"` (`analysis/sends.py:63`). Powers:
  `TowerPower_Boost`, `BloonPower_Boost`, `TrackPower_RedHotSpikes` (`analysis/_core.py:40-41`, `reactions.py:60`).

### 1.2 Observation (what the decision layer reads)

`bloonsim/match/observation.py`: `build_observation(ms, gd, player, visibility, since_tick) -> Observation` :154.
`Observation` :130: `player, tick, time, round, round_phase ("PRE_GAME"|"ROUND"|"BETWEEN"|"OVER"), next_round_in,
next_income_in, me: PlayerView, opponent: PlayerView, my_board: BoardView, opponent_board: BoardView, send_menu:
tuple[SendOption], events: tuple[Event], action_results: tuple[ActionResult], match_over, winner,
own_field_sends: tuple[(first_tick, bloonset, bloon, spawned, quantity, new), ...]` :151.
`PlayerView(index, cash, income, lives, powers: tuple[PowerView(power, uses_left, ready_in)], loadout_towers)` :120.
`BoardView(side, map_side, towers: tuple[TowerView], bloons: tuple[BloonView], collectables, incoming_sends:
tuple[SendView(bloonset, camo, regrow, queued_tick)])` :110. `TowerView(id, type_name, x, y, p1, p2, kind
("tower"|"aircraft"|...), targeting, ability_ready: tuple[(slot, seconds_left)] | None, sell_value (own only), angle,
flight_path)` :25. Live visibility is `VisibilityConfig.memory()` (`match/config.py:67`): opponent cash / income are
NET_SYNCED (2 s cadence), everything else exact. The live state object is `live.state.GameState(obs, base)`
(`live/state.py:81`), built by `state_from_importer(importer, player, since_tick, *, fork_config=None, base=True)`
:130; `fork_base(importer, extra=None)` :115 gives a plain-match `MatchState` the native engine forks.

### 1.3 Fork pool

`bloonsim/fork/pool.py`:
* `ForkJob(kind, plan, reactions=(), leak_hint=None, policy=None, set_key="none", end_tick=None, allowance=0,
  escalation=0, reference=False, shadow_ref=None, buys=(), ours=(), his_reactions=(), me=-1, his_delay=0)` :107;
  `kind in ("kill","vuln","econ","plan")`. `ForkJob.key` :138 does NOT include `policy`: two plan jobs with different
  policies collide unless `set_key` differs. `run_job(forker, job)` :178 is the one code path.
* `ForkPool(gd, workers=None, *, lookahead=None, strict=True, timeout=None, recipes=True, verify_recipes=False)`
  :869; `shared_pool(workers, gd, *, lookahead=None) -> ForkPool` :1289; `executor_for(workers, gd, *,
  lookahead=None)` :1303 (0 = `InProcessExecutor(strict=False)` :580). `ForkPoolError(kind, message, detail)` :90.
* Session (`ex.open(forker)` :953 -> `_PoolSession`): `prefetch(jobs)` :791, `result(job)` :799 (blocking, raises
  `ForkPoolError`), `results(jobs)` :820, `prefetch_all(jobs)` :826, `prefetch_batches(jobs, batch=48, *,
  front=False)` :832, `results_batched(jobs, batch=48)` :849, `close()` :855. Determinism: budgets are counted on
  consumption, records are a pure function of (base, job): identical on 0/1/16 workers (module docstring :20-23).
  `PoolStats` :477; `CycleBudget` :1332. Jobs and policies are pickled with GameData by reference (`dumps(obj, gd)`
  :230): a job may not hold a `MatchState` or `GameData`.
* Forkers. `KillFinder(state, side, gd, *, sim_s=30.0, lives_margin=0.0, reactions=REACTIONS, assume_ready=False,
  strip_attacker=False, require_native=True, attacker_cash=None, executor=None, escalate=0.0, reaction_delay=0,
  places=True, defender_forks=3, defender_towers=None, defender_fixes=(), delay_by_class=(), focus=False,
  robust_mode="joint", pro_responses="auto", burst_window="auto", observed_profile=None)` (`killfinder.py:445`).
  `side` is the defender, the attacker `1 - side`; the base is `prepare_fork(state, keep_alive=[attacker])`
  (`analysis/_core.py:144`). `session()` :828, `close()` :836, `kill_job(plan, reactions=(), *, leak_hint=None,
  end_tick=None)` :851, `fork(job)` :867 (counts `forks`/`ticks`), `run(plan, reactions=(), *, leak_hint, end_tick,
  reference, shadow_ref) -> _Fork` :894 with `_Fork(verdict "kill"|"held"|"unresolved"|"error", lives_before,
  lives_taken, leak_tick, death_tick, end_tick, ticks, bought, rejected, note, escalated, subforks, sub_ticks,
  delay, choices, spent, sold)` :326. Reaction names the defender model understands: `KNOWN_REACTIONS =
  ("tower_boost","red_hot_spikes","sell_buy","income","powers","abilities")` :107 plus `"pro:<i>"`, `"save"`,
  `"up1"`, `"takedown"` (:700-717). `horizon_end(plan)` :808.
  `VulnForker(state, me, gd, *, sim_s=15.0, attacker_cash=None, tolerance=0, next_decision=None, period=6,
  stamp_delay=0, strip_attacker=False, require_native=True, defender_cash_bonus=0.0, executor=None, escalate=0.0)`
  (`vulnfinder.py:433`): `plan_job(ours, his_plan, his_reactions, end_tick, set_key, his_delay=0, *, me=None,
  policy=None) -> ForkJob` :869; `run_plan(ours, his_plan, his_reactions, end_tick, *, set_key="plan", me=None,
  his_delay=0, policy=None) -> PlanOutcome` :916 (to `end_tick`, then on to T_clear, cap `tick0 +
  plan_timing.horizon_max_ticks`); `run_vuln(plan, policy, *, set_key, end_tick, ...) -> ForkOutcome` :526;
  `econ_job(buys, end_tick, set_key)` :772 / `run_econ(...) -> EconOutcome(cash, income, uncollected, expired,
  bank, sell, lives_lost, dead, payouts, cash_at_payouts, round_starts, ...)` :780; `set_eco_stream(rows)` :482.
  `PlanOutcome(ours: SideRead|None, his: SideRead|None, end_tick, ticks, error, verdict, round, subforks,
  sub_ticks, set_key, note, choices, leak_tick)` (now `fork/forker.py:23`); `read_side(ms, side, gd, *, start,
  death_tick)` (now `fork/forker.py:53`) -> `SideRead(lives, cash, income, uncollected, expired, bank, sell, farm_rate, def_steps,
  powers_left, farms, farm_tiers, dead, death_tick)` (now `search/value.py:58`). `fork_all(ctx, cands, branches_of, H, *,
  info=None)` (`plan/forks.py`, deleted 2026-11-06; its successor is `search/evaluate.fork_batch` :767) is the batch pattern to copy (one `VulnForker` per side, `prefetch_batches`,
  then `fork(job)` per pair).
* Fork budget facts (PLAN §0): clone 12 us, 720-tick fork 5-20 ms, 3,600-tick blimp fork 35-90 ms, 8 workers.

### 1.4 How an opponent is plugged into a fork today

* Branch table: `opponent_branches.branches(ctx, candidate, *, max_branches=5) -> list[Branch]`
  (`decision/plan/opponent_branches.py`, deleted 2026-11-06; now `search/evaluate.branches_for` :356); `Branch(key, weight, plausible, his_plan: RushPlan|None,
  reaction_set: tuple[str,...], his_sells, delay, note)` (now `search/evaluate.py:89`). A `reaction_set` is a tuple of
  `KNOWN_REACTIONS` names driven by `KillFinder._drive` inside `run_plan`; `his_delay` sets the forker's
  `reaction_delay` for that fork only (`vulnfinder.py:1034-1036`). `pro_responses(ctx)` (opponent_branches, deleted 2026-11-06) -> `{threat class:
  ((entry, ...), ...)}` with entry `[dt, op, tower_type, path, power]` (`humanreact.py:359`).
* Our side inside a fork: the `policy` slot. `run_vuln` calls `policy.decide(ReactionView(tick, lives, started,
  results, names, cash))` at the decision ticks `next_decision + k * period` and submits the returned actions at
  `now + stamp_delay` (`vulnfinder.py:652-663`); the protocol it consumes is: attribute `idle: bool`, methods
  `fork_copy()`, `decide(view) -> list[Action]`. `run_plan` uses it only when `self.side == me` (:961).
* Harness opponent: `players/pro.py:ProReplayPlayer` replays one recorded slot's `inputs/<id>.json` open loop
  (`Player` protocol `reset(info: MatchInfo)`, `act(obs) -> Sequence[Action]`, `players/base.py:36`).
* Rush enumeration (reused by W3 and W5): `rushes.lattice_for_state(state, sender, gd, *, cash=None, income=None,
  powers=None, spacing_options=DEFAULT_SPACINGS, **kw) -> Lattice` (`rush/lattice.py:1356`); `Lattice.plans(
  max_plans=256, fractions=FRACTIONS)` :1090, `.minimal_plans(bloons)` :1212, `.cheap_plans(n)` :1235,
  `.siblings(plan, steps=8)` :1279, `.variant_plans(plan)` :1029; `upcoming_threat_plans(state, sender, gd, *,
  cash, income, powers, families, horizon_s, bloons, boost_variants)` :1449; spacings `"allout" | "spaced:G" |
  "delay:D" | "human"` :167. `RushPlan(sends: tuple[SendOrder], purchase_ticks, wave_starts, wave_pops,
  first_spawn_tick, boost_tick, composition: tuple[(variant key, count)], spacing, boost ("none"|"first"|"mid"|
  "exit"), fraction, level, cost, eco, rbe, prior, tick0, family, tags)` :272; `.key` :296, `.burst(power)` :326
  (the enactor's schedule), `PowerAvail.from_state(state, player, gd, *, variants)` :248. `burst.exit_boost_tick
  (purchase_ticks, anchor, spawn)`, `burst.boost_lead(comp_key, blimp)` (`rush/burst.py`).

### 1.5 Live loop, decision entry, enactor

* `LiveLoop(feed, player, actuator=None, clock=None, *, period_ticks=6, realtime=True, deadline_s=None,
  event_deadline_s=0.4, preempt=True, log_path=None, step_timeout=5.0, fork_config=None, warm_up=True,
  think_mode=None, aim=None, screen_probe=None, refuse_decisions=10, stop_fn=None)` (`live/loop.py:1053`).
  `on_frame(st)` :1480 dispatches an `"event"` decision when `IntervalHeads.entries(obs)` shows a new wave on our
  track, else a `"periodic"` one every `period_ticks`; `_dispatch` :1447 builds `DecisionRequest(seq, kind, obs,
  fork, since, deadline, ...)` :322 via `state_from_importer`; `_decide(req)` :1381 calls **`self.player.decide(req)
  -> (actions, info)`** :1395 (the one call site W10 replaces) then `_issue(actions, req, early, burst, tags)` :1226.
  `LivePlayer(player, index, forks)` :355 adapts a `Player` (`reset`, `act(obs)`, optional `bind_match(view, index)`
  whose `view.state` is the fork base, `warm_up(obs)`, `act(obs, urgent=True)`), `decide` :590.
  `make_search_player(gd, index, info, *, preset_name="default", workers=2, clock, overrides, pool, decider,
  log_sink, match_id, seed, think_mode, echo=print, spot_margin=0.0) -> LivePlayer` :762 is built by
  `live/run.py` (the `live` / `practice` / `arena` commands) and by `run_trace`.
* Enactor guard: `_guard_verdict(action, obs)` :706 submits PlaceTower / UpgradeTower / SellTower / SendBloons /
  ActivatePower only with a plan token (now `search/root.py`: `make_token(seq, label, actions)` :116,
  `stamp(actions, token)` :130, `token_of(action)` :138, `verify(action, token)` :145, `clear_tokens(keep)` :151;
  eco-type placements / tiers exempt).
* Enactor protocol (`live/enact.py:221`): `submit(action, *, tick, obs=None, decision=0, early=False) -> Ticket`
  (`MemoryEnactor.submit` also takes `gap_s: float | None` :652), `observe(frame)`, `poll() -> list[ActionResult]`,
  `pending() -> int`, `cancel(ticket) -> bool` (MemoryEnactor: always False :592), `capabilities()`, `close()`;
  `MemoryEnactor.tag(action, urgency) -> bool` :641. `Ticket(id, action, tick, t_submit, decision, early)` :181;
  `ActionResult(ticket, action, status "ok"|"failed"|"refused"|"dropped", reason, t_submit, t_input, t_effect,
  detail)` :193; act.jsonl row fields `act_row` :448 (`seq, decision, decision_id, tick, early, kind, action,
  t_submit, t_first_input, t_last_input, t_verified, verify_tick, ok, reason, attempts, dry_run, t_frame_source,
  frame_to_input_ms, frame_to_verified_ms, plan_error, rejected, effect, status`). Test doubles: `DryRunEnactor`
  :297, `FakeEnactor(script, *, clock, input_s, work_s, threaded, capabilities)` :333.
* Supersede / drop rules today (`screen/actuator.py` docstring :32-44): an order is dropped when superseded by a
  newer decision's order with the same `order_key` (kind + target) or when stale past `max_age_s` (purchases never
  stale); **a decision-paced order (submitted with `gap_s`) is never superseded and never re-planned** :36-41. The
  pacing tables are `rush/human_timing.json` key `executor` (`screen.actuator.HumanGaps`).
* Budgets checked over the logs: `live/budgets.json` windows (`loop_act` think_ms p95 100 ms, `event_think_late` 6
  ticks, `r4_reaction` 500 ms, `r8_13_sell_upgrade` 1500 ms, `r18_fix` 3000 ms, `r20_24_cash` 0 violations).

### 1.6 Dataset, records, resync replay

* `game_data/datasets/real_matches/{manifest.json, matches.jsonl, inputs/<id>.json, tables.json, pro_tables.json,
  positions/}` (`trace/dataset.py:10-17`, `default_dataset_dir()` :119). Record schema :19-49: `match_id, kind,
  map, sides, mode, ruleset, players[{slot, side, towers, powers, lottery, name}], room, rounds[{round, start[2]}],
  series{slot: [[tick, cash, income, lives]]}` (every GT net tick, ~2 s), `round_state`, `lives{slot: [[tick,
  lives]]}`, `actions[{tick, p, r, dt, type, cash_before, income_before, tower, tower_type, x, y, path, tier, tiers,
  upgrade, bloonset, camo, regen, bloon, count, cost, eco, power, category, mode, slot, command, args}]`, `sends[{tick,
  p, r, dt, bloonset, bloon, count, interval, camo, regen, cost, eco, arrive, head, end, queue_pos, wave_id}]`,
  `counts`, `result{final_lives, final_round, winner, ended, leader}`, `host_schedule [[tick, round, client]]`
  (replay records, `replay/record.py:253`). Loaders: `load_matches(ds) -> list[dict]` :812, `load_inputs(ds,
  match_id) -> (list[TimedAction], tower_ref)` :831. `inputs/<id>.json` = `{"format": "bloonsim-timed-actions",
  "version": 1, "tower_ref": "placement_ordinal", "actions": [{tick, player, type, args, late?, tracker_only?,
  rng_after?}], "notes"}` (`trace/inputs.py:3-16`); `TimedAction(tick, player, action, late=False,
  tracker_only=False, rng_after=False)` :49.
* Extractor: `replay/record.py:extract(rep, path=None, gd=None) -> (record, inputs_json)` :589,
  `REPLAY_EXTRACTOR_VERSION = 5` :83, `ingest(path, ds, gd)` :824, `mirror_inputs(rec) -> list[TimedAction]` :264
  (HostStartRound per round, HostRoundScheduled per `host_schedule` row, SetLives per lives change, SetCash per
  series sample). Replay wire fields with the seeds (`docs/ground_truth/REPLAY_FORMAT.md:100-102`): event 13
  `HostStartingARound(host_time, round, seed)`, event 15 `OpponentBuiltATower(id, tower_flag, x, y, seed, value,
  subtower_ids, tier_p1, tier_p2)`; `replay/mapping.py` drops both seeds today.
* Resync replay: `trace/propos.py:replay_record(rec, actions, gd, want, *, config=None, until=None, probes=(),
  resync=None) -> Recon` :250; `Recon(states: dict[int, MatchState], samples, rejected, end_tick, result, wall_s,
  offset, lives, resync, leaked, retried)` :221; `record_config(rec, gd, *, resync=None) -> MatchConfig` :181;
  `fidelity(rec, recon, tick) -> {ok, reasons, deviation, rejected_other}` :366 with `FID_SAMPLES=3, LIVES_TOL=3,
  LIVES_TOL_REL=0.05, CASH_TOL_ABS=150, CASH_TOL_REL=0.10, CLOCK_TICKS=15, LEAK_WINDOW_S=30` :107-130;
  `fork_base(ms)` :435 (participant config, auto-collect off); `summary(ms, slot)` :447; `find_positions(rec,
  per_match)` :501; `build_record(rec, actions, *, per_match, replay, resync)` :586; `write_positions` /
  `read_positions` :657/:668; `archive/tools_2026-11-14/pro_positions.py build` :76. Rush rows: `dataset_tables.rush_events(rec)`
  :447 -> `[{match_id, map, sender, defender, round, dt, tick, span, sends, cost, eco, family, top_bloon,
  camo_frac, regen_frac, composition, boosted, income_before, cash_before, payouts_since_eco_send, bank_rate,
  first_spawn, spawn_end, window_end, lives_before, lives_after, lives_lost, held, died, reaction_delay,
  power_delay, response[{dt, type, tower_type?, upgrade?, power?, mode?}], responses}]` :494-512; `FAMILIES =
  ("RBG","YP","BWZ","Lead","Rainbow","Ceramic","Blimp")` :89, `ROUND_BUCKETS` :93. `humanpos.find_events(rec)` :261
  (rush + leak events with `tick`, `sends`, `boost`, `outcome`), `recorded_plan(human, ms, gd) -> RushPlan` :501,
  `fork_state(ms)` :477. Live positions: `trace/position.py:positions_at(trace, ticks) -> dict[int, Position(trace,
  tick, player, importer, state, imported_tick, build_s, obs_cache)]` :123, `Position.obs(player)` :56, `.fork()` :63.
  Live sessions: `game_data/live_sessions/<id>/{dec.jsonl.gz, act.jsonl, lat.jsonl, summary.json,
  traces/validation/*.btrace}`; the 20 matches = `e10_match2 .. e10_match22_ceramic` (+ `7b`, `7c`, `9b`, `10b`) and
  the v2 matches `arena_20261106T040549Z` (v2-1), `arena_20261106T043203Z` (v2-2); named ticks in
  `tests/helpers/_live_positions.py:23-39` (`SESSION_FILES`, `POSITIONS`).

### 1.7 Pro tables the generator reuses

| File | Loader | Keys used |
|---|---|---|
| `loadout/plans/pro/<map>/<loadout key>.json`, `_pool/<key>.json` | `lines.load_line(path)`; `Line.build: [LineStep(kind, tower, ref, path, position, position_side, min_cash, min_round, book_slot, target)]`; builder `prolines.build_steps(med, members, towers, price, *, spots)` `:440` | the six-purchase opening (`OPENING_K=6` :149) with recorded spots per side |
| `maps_ai/book_pro.json` | `book.load_book(BOOK_PRO_PATH)` `:283`, `side_spots(book, map, side) -> {tower: [(x, y)]}` `:297`, `assign_refs` `:307` | k-th spot of a type per (map, side) |
| `loadout/loadouts.json` | `loadouts.load_table()`, `choose(...)`; `MANUAL_AIM_TOWERS` `:106`, `SELECTABLE=3` | `maps[map].any[{key, towers, weight, n, wins, losses}]` |
| `rush/human_timing.json` (schema `bloonsim-human-timing` v2, `tools/timing_tables.py:68`) | `json` | `reaction.{classes[family], all}.{first_input, first_spend}` (p5..p95 grid), `executor.<gap kind>.q`, `send_bursts.same_set/switch/nine_sends_s`, `pairs`, `rate_caps` |
| `rush/rush_profile.json` (schema `bloonsim-rush-profile`) | `profiles.load_profile()`; `RushProfile.tolerance_table`, `.outside` | `rounds[r].{rate, rushes, player_rounds, cost.{p10..p90}, families{}, size{sorted}, lives_lost.{p75, any}}` |
| `economy/farm_curve.json` | `ledger.load_farm_curve()` `:184`, `curve_rem_rounds(r)` `:199`, `curve_farms_p90(r)` `:291` | `rounds[r].{farms, tiers, banks, rem_rounds}.{p25,p50,p75,p90}`, `game_len.p50 = 19` |
| `economy/income_curve.json` (v1) | `curves.load_income_curve()`, `target_income(curve, q, r)` `:151`, `eco_send(curve, r)` `:162` | `rounds[].{round, n, p10..p90, eco_send, eco_send_share}` |
| `opponent/human_reactions.json` | `humanreact.load_model() -> HumanReactionModel` `:249`; `.row(cls)`, `.delay(cls, q)`, `.freq`, `.reactions(cls, min_freq)` | `classes[family].{n, responded, delay_samples, kinds, powers, placed, died, power_given_held}`, `all` |
| `opponent/human_responses.json` | `humanreact.load_responses()`, `response_sets(table, cash, loadout)` | per class the recorded response sequences `[dt, op, tower_type, path, power]` |
| `rush/rush_burst.json` | `burst.gaps_for`, `boost_lead`, `exit_boost_tick` | `gaps.{same, change}.grid`, `boost.lead.{grid, p50=68}`, `order.moab_first_share` |
| `search/plan_timing.json` (`plan_timing/1`) | `search.horizon.load_timing()` `:32` | `horizon_ticks 593, payout_ticks 360, horizon_max_ticks 4800, decision_period_ticks 60, churn_ticks 600` |
| `archive/tower_count_curve/tower_count_curve.json` | `plan.invariants.pro_tower_count(r)` (deleted 2026-11-06; now read in `search/candidates.py:164`) | `p75_by_round` |
| `archive/dead_tables/bloonsim/decision/value_fit.json` (`value_fit/1`; archived) | `plan.value.load_fit()` (deleted 2026-11-06) | `beta_L, beta_E, beta_P, beta_D` (kept for reference only) |

Economy generators to reuse (`economy/ledger.py`): `candidates(farms: [(id, type, p1, p2)], *, cost_of, place,
max_farms, max_moves, bank=False, tier_cost=None, sell_of=None, free=None, reserves=None) -> list[EconMove]` :583,
`EconMove(kind, key, cost, action, label, before, after, n_eco, afford_tick, then, sold)` :64, `next_tier(p1, p2,
bank)` :569, `sell_fund(...)` :654, `withdraw_moves(...)` :494, `withdraw_cash_move(banks)` :530, `bank_params(gd,
typ, p1, p2) -> (deposits/round, cap, income change)` :330, `bank_round` :359, `bank_growth` :369, `bank_split` :392,
`farm_rate(gd, farms)` :247, `economy_parts(board, income, gd, rnd)` :254, `rem_rounds` :173, `rem_payouts` :211,
`eco_value(n, *, cost, income_change, payouts, p_rem)` :153, `eco_chain(free, reserves, cost, quota)` :158,
`BankLedger` :428. Payout ticks: `analysis.eco.payout_ticks(timer, t0, t1, period=gd.rules.give_cash_timer)`
(`analysis/eco.py:53-77`; used as in `plan/candidates.py`, deleted 2026-11-06). Kill lattice plan enumeration = §1.4
`lattice_for_state` (the whole of `rush/lattice.py` stays). Board helpers the type scripts need:
`reactions.sell_values(ms, gd, side, types)` :110, `sell_buy_actions(ms, gd, side, *, eco_types, cash, sell,
with_cost)` :121, `placement_candidates(ms, gd, side, types)`, `rhs_point(gd, map, side)` :98,
`track_point` :81; `killfinder._cheapest_upgrade`, `_upgrades_dearest_first`, `_ability_actions(ms, gd, side,
ready_only)`, `KillFinder._power_actions(ms)` :605.

---

## 2. New modules

### 2.1 W1: `tools/build_positions.py` + `bloonsim/trace/positions.py`

Output `game_data/datasets/real_matches/positions_v6/<match_id>.jsonl` (git-ignored), one header line then one row
per (player, decision tick); `positions_v6/_index.json` per match: `{match_id, map, room, rows, fidelity_ok_rows,
first_divergence_tick, extractor_version, wall_s}`. Rebuilt by one command:
`python3 -I tools/venv_run.py . tools/build_positions.py [--dataset DIR] [--out DIR] [--matches ID ...] [--workers 8]`.

```python
# bloonsim/trace/positions.py
SCHEMA = "bloonsim-positions"; SCHEMA_VERSION = 6
DECISION_TICK_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower", "UseAbility",
                       "WithdrawBank", "SetTargeting")          # every action of either player = a decision tick
EXTRA_TICKS = ("round_start", "payout", "rush_first_spawn")      # also a row at each of these per player
def decision_ticks(rec: dict, *, every_payout: bool = True) -> list[tuple[int, int]]   # (engine tick, player)
def row_at(rec: dict, recon: "propos.Recon", tick: int, player: int, gd) -> dict      # one row (schema below)
def build_match(rec: dict, actions: list[TimedAction], gd, *, out: Path, every_payout=True) -> dict  # _index entry
def iter_rows(path: Path) -> Iterator[dict]
def load_index(root: Path) -> dict[str, dict]
```
Row schema (JSON, keys fixed):
```
{"type": "position", "match_id", "tick" (engine), "frame" (record tick), "round", "player", "map", "side",
 "boards": {"me": [[type, p1, p2, x, y, targeting]], "them": [...]} (kind == "tower" only, AcePlane excluded),
 "cash": {"me", "them"}, "income": {"me", "them"}, "lives": {"me", "them"},
 "bank": {"me": [[tower_id, balance_model]], "them": [...]}          # econ.BankLedger over the board history
 "farm_rate": {"me", "them"},  "banana_value": {"me", "them"}       # farm_rate x collected share since the round start
 "sends": {"on_me": [[first_spawn_tick, bloonset, camo, regrow, remaining]], "on_them": [...], "in_flight": [...]},
 "powers": {"me": [[power, uses_left, ready_in_s]], "them": [...]}, "abilities": {"me": [[tower_id, slot, ready_in_s]], "them": [...]},
 "next": {"type", "tick", "class"}       # the player's next action; class in {"economy","defence","attack","eco_send","none"}
 "rush": null | {"family", "cost", "sender", "first_spawn", "window_end", "lives_lost", "died", "reaction_delay"},
 "fidelity": {"ok": bool, "reasons": [...]} (propos.fidelity at this tick), "native": null | reason}
```
`class` mapping: PlaceTower/UpgradeTower of `ECO_TOWERS`, WithdrawBank -> economy; other PlaceTower/UpgradeTower/
SellTower/SetTargeting/UseAbility/defensive ActivatePower -> defence; a SendBloons inside a `rush_events` cluster ->
attack, else eco_send. Replay engine: `propos.replay_record(..., resync=True)` with `want = decision ticks`.

Extractor v6 (`replay/record.py`, bump `REPLAY_EXTRACTOR_VERSION = 6`): (a) `mapping.py` keeps event 15 `seed` on the
PlaceTower (new field `PlaceTower.rng_state: int | None = None`, `metadata={"digest": "unless_default"}`, the
`UpgradeTower.rng_state` precedent `actions.py:32`; `match.match` apply sets `TowerState.rng_state = seed mod
(2^31-1), 0 -> 1` on a mirror field only) and event 13 `seed` on `HostRoundScheduled(round, threshold, seed: int |
None = None)` (the spectator start applies `RoundState.round_seed = seed`; `actions.py:148-150` says the spectator
path skips the round seed today: this is the engine change W1 owns, pinned by one synthetic test on
`archive/tests_2026-11-14/replay/`); (b) `counts[slot][round]["CollectAt"]` already holds event-31 collect counts (`record.py:715`):
`banana_value` = `econ.farm_rate` x min(1, collects / expected shots). Deviation: no test today proves the game's
per-tower seed is `tower+0x330` as applied by the sim's RNG consumer order; W1 reports the first-divergence tick
with and without the seeds (`_index.json.first_divergence_tick`, `seeds: "on"|"off"`), 285-match table in
`game_data/datasets/real_matches/reports/positions_v6_fidelity.md`.

Acceptance (PLAN §4, §5 W1): one row per decision tick for all 285 pro matches (`propos.select_records(rooms="pro")`),
`fidelity.ok` share reported per match and per round band; the build runs under 25 min on 8 workers; a rebuilt file
is byte-identical (sorted keys, `_json`).

### 2.2 W3: `bloonsim/opponent/`

`types.py`
```python
ROUND_BANDS = dataset_tables.ROUND_BUCKETS          # ((1,5),(6,10),(11,15),(16,20),(21,25),(26,30),(31,999))
THREAT_CLASSES = dataset_tables.FAMILIES
FAMILY_PREFS = ("upgrade", "new_tower", "sell_farm", "ability", "boost", "spikes", "none")
@dataclass(frozen=True)
class Latency: mu: float; sigma: float; n: int          # log-normal of ticks; q(p) = exp(mu + sigma * z_p)
@dataclass(frozen=True)
class DefenderType:
    name: str                                          # "upgrades_in_place" | "new_tower_panic" | "sell_farms" | "ability_first" | "boost_first" | "no_reaction" | "self" | ...
    prior: float                                       # per-arena prior weight (sums to 1 over types)
    latency: dict[str, Latency]                        # key f"{band_lo}-{band_hi}|{threat class}" | "*"
    spend_fraction: Latency                            # log-normal on (0,1] of (cash + sellable) spent; clipped
    family: tuple[str, ...]                            # FAMILY_PREFS in preference order
    sells: bool; boosts: bool; abilities: bool; spikes: bool
    def latency_q(self, band: int, cls: str | None, q: float) -> int
    def latency_draw(self, band: int, cls: str | None, u: float) -> int     # u in [0,1) from rng.Stream.random()
def load_types(path=TYPES_PATH) -> tuple[DefenderType, ...]       # bloonsim/opponent/defender_types.json
```
`defender_types.json`: `{"schema": "defender_types/1", "manifest_sha", "rushes_fit": int, "holdout": [...],
"types": [DefenderType as dict], "labels": {"<match_id>:<rush idx>": "<type>"}}`.

`fit.py` (`python -m bloonsim.opponent.fit [--dataset DIR] [--holdout 0.2] [--k 6]`):
```python
def rush_rows(recs, positions_root: Path | None) -> list[dict]   # rush_events + humanreact.rush_reactions, joined to the positions_v6 row at first_spawn (defender cash/income/board/sellable)
def features(row) -> tuple[float, float, str, bool]              # (delay ticks, spend fraction, first-response family, sold anything)
def fit_types(rows, *, k=6, seed=1) -> tuple[DefenderType, ...]  # k-means on features (seeded rng.Stream), latency log-normal per (band, class) with pooled back-off at n < 20, hand labels from FAMILY_PREFS
def fit_send_model(rows, recs) -> dict                            # send_model.json
def write(types, send_model, *, out_dir)
```
`send_model.json`: `{"schema": "send_model/1", "cells": {"<band>|<income bucket>|<cash bucket>|<lives bucket>":
{"n", "p_rush", "families": {family: p}, "size_over_income": {"p25","p50","p75","p90"}, "boosted": p}},
"templates": {"<round>": [{"family", "sends": [[bloonset, count, camo, regrow]], "boost": "none"|"before"|"after",
"cost_p50", "share"}]}}` (income edges `INCOME_EDGES`, cash edges `CASH_EDGES`, lives buckets (0-50, 51-100,
101-150), `dataset_tables.py:94-95`).

`policy.py`
```python
@dataclass(frozen=True)
class Menu:            # precomputed on the belief state at construction: the actions a script may take, plain data
    upgrades: tuple[tuple[int, float, Action], ...]   # (covers-leak rank, price, UpgradeTower) dearest-covering first
    new_towers: tuple[tuple[float, Action], ...]      # (price, PlaceTower at the pro spot of the loadout type)
    sells: tuple[tuple[float, Action], ...]           # (sell value, SellTower) plantations first, never x-3+ banks
    abilities: tuple[Action, ...]; boost: Action | None; spikes: Action | None; other_powers: tuple[Action, ...]
class OpponentPolicy:
    """Runs in the forker's own side slot: conforms to the ReactionPolicy duck protocol VulnForker.run_vuln consumes
    (vulnfinder.py:652-663): attribute ``idle``, ``fork_copy()``, ``decide(view) -> list[Action]``. Plain data only
    (picklable without MatchState / GameData: forkpool.dumps)."""
    def __init__(self, dtype: DefenderType, menu: Menu, *, band: int, latency_ticks: int, spend_fraction: float,
                 cash_now: float, sellable: float, tick0: int, name: str) -> None
    idle: bool
    def fork_copy(self) -> "OpponentPolicy"
    def decide(self, view: "reactions.ReactionView") -> list[Action]
def menu_for(state, side: int, gd, *, loadout: tuple[str, ...], priors) -> Menu
def make_policy(dtype, state, side, gd, *, band, cls, u_latency: float, u_spend: float, tick0, loadout, priors) -> OpponentPolicy
```
Semantics of `decide`: trigger = the first `view.started` wave whose `names` entry is not a pure eco set
(the `opponent_branches._eco_wave` rule, deleted 2026-11-06; now `opponent/belief.eco_wave` :153) at tick `t0`; at the first decision tick `>= t0 + latency_ticks` spend
`spend_fraction x (view.cash + sellable)` down the family preference: `boost` / `abilities` / `spikes` first when the
type has them (free), then sells (only as far as needed), then upgrades (covering first), then new towers; one burst,
then `idle = True`; a refused action (`view.results`) is retried once at the next decision. The `"self"` type (our own
answer inside the P1 branch) is the same class with latency fitted from the live sessions' act.jsonl
`frame_to_verified_ms` (p50/p95; refit after W8).

Required engine-side change (W3 owns, one guard): `VulnForker.run_plan` takes the policy branch only when `self.side
== me` (`vulnfinder.py:961`); make it `policy is not None and his_plan is not None` so a forker on HIS field (`side =
him`, `me = us`) runs an `OpponentPolicy` for him while our candidate (`ours`) is stamped on `me` by `_plan_ours`
(:884). Test: a fork with the `"no_reaction"` policy equals the same fork with `his_reactions=()` (same record).

`belief.py`
```python
TEMPERATURE = 0.5; PRIOR_MIX = 0.10; SUPPORT_MIN = 0.05; SUPPORT_MAX = 3
@dataclass(frozen=True)
class ObservedEvent: tick: int; kind: str   # "purchase"|"sell"|"boost"|"power"|"ability"|"silence"; family: str|None; delay_ticks: int|None; spend: float|None; round: int
class Belief:
    def __init__(self, types: tuple[DefenderType, ...], *, prior: dict[str, float] | None = None) -> None
    p: dict[str, float]                                    # categorical over type names
    def update(self, ev: ObservedEvent) -> None            # p_i <- (p_i * L_i(ev))**TEMPERATURE, renormalise, mix PRIOR_MIX toward prior
    def support(self) -> tuple[tuple[str, float], ...]     # types with p >= SUPPORT_MIN, top SUPPORT_MAX, weights renormalised
    def row(self, tick: int) -> dict                       # {"tick", "p": {...}, "n_events", "last": ev}  (logged every decision)
def events_from(obs_prev: Observation | None, obs: Observation, *, rush_first_spawn: int | None, gd) -> list[ObservedEvent]
```
Likelihoods: purchase / sell / power at delay d in a rush window -> the type's latency pdf at d x family match
(1.0 preferred family, 0.3 other, 0.05 never); `silence` past the p75 of the type's latency with the rush still on
-> `1 - cdf(d)`; outside a rush window only `boost`/`power` events update. `events_from` reads
`Observation.events` kinds `tower_placed`, `tower_upgraded`, `tower_sold`, `power_activated`, `ability_used` of his
(`observation.py:382-390`) and `own_field_sends`.

`sends.py`
```python
@dataclass(frozen=True)
class RushTemplate: family: str; sends: tuple[SendOrder, ...]; boost: str; cost: float; share: float
def templates(round: int, send_model: dict) -> tuple[RushTemplate, ...]
def affordable_rushes(obs: Observation, state, gd, *, him: int, cash_hi: float, income: float, boost_ready: bool,
                      horizon_s: float = 6.0, max_plans: int = 6) -> list[RushPlan]
```
`affordable_rushes` = the templates of `obs.round` and `obs.round + 1` priced by `lattice_for_state(state, him, gd,
cash=cash_hi, income=income, spacing_options="human", boost_variants=True)` (`.plans()` filtered to the template
compositions, plus `.minimal_plans()` and `upcoming_threat_plans`), ordered by RBE descending; `cash_hi` = his
belief cash upper bound (§2.5 fix 3) plus the payouts within `horizon_s`.

Acceptance (PLAN §3B): on the 20 % held-out rushes, replaying each recorded rush with the real defender replaced by
the type sampler (3 latency draws x support types), the sampled leak distribution covers the real leak within one
life bucket (`(0, 1-5, 6-20, 21-50, 51-150)`) for >= 80 % of rushes; the top-posterior type after the first observable
act matches the hand label on >= 70 % of 100 held-out rushes. Tests `archive/tests_2026-11-14/opponent/`: `test_types_roundtrip`,
`test_belief_update_never_collapses` (one event leaves every type >= PRIOR_MIX x prior), `test_policy_is_plain_data`
(pickles without a MatchState), `test_policy_equals_no_reaction_fork`, `test_affordable_rushes_pinned` (m19:t8704
his $900: an all-in appears; m6:t18537 his $1,975: the r18 MOAB appears).

### 2.3 W5: `bloonsim/search/candidates.py`

```python
KINDS = ("hold", "economy", "defence", "attack")
@dataclass(frozen=True)
class Candidate:
    id: str              # f"{kind}:{choice}[:{variant}]", unique within a decision, stable across decisions
    kind: str; choice: str   # choice point: "farm.place" | "farm.tier:<id>:<path>" | "bank.chain:<id>" | "withdraw" | "plant.cycle:<id>" | "eco.chain:<set>" | "sched:<k>" | "tier:<id>:<path>" | "new:<type>" | "target:<id>:<mode>" | "compound" | "ability" | "power:<name>" | "cycle:<id>" | "rush:<family>" | "pressure:<family>"
    actions: tuple[tuple[int, Any], ...]   # (tick offset from the decision tick, Action), sorted; offset 0 = now
    cost: float; sales: float
    plan: RushPlan | None = None           # attack: our sends (schedule = plan.burst())
    boost: str = "none"                    # "none" | "first" | "exit" | "bait"  (bait: unboosted now, boost twin queued after his boost expires)
    checkpoints: tuple[int, ...] = ()      # economy schedules: the payout ticks (offsets) the actions are keyed to
    prior: float = 0.0                     # pro prior of the choice (data only, logged)
    sold_ids: tuple[int, ...] = (); upgraded_ids: tuple[int, ...] = (); new_types: tuple[str, ...] = (); power: str | None = None
    note: str = ""
    @property
    def net_cost(self) -> float
@dataclass
class SearchContext:     # everything a decision reads (built by the live player / the proof tools)
    obs: Observation; state: MatchState; gd: Any; me: int; tick: int; round: int; map_name: str; side: str
    loadout: tuple[str, ...]; his_loadout: tuple[str, ...]; cash: float; free: float; income: float
    seed: int; budget_forks: int = 150; wall_s: float = 1.5; enact_ticks: int = 48; cache: dict = field(default_factory=dict); notes: list[str] = field(default_factory=list)
@dataclass(frozen=True)
class Priors:            # the tables of §1.7, loaded once
    tier_paths: dict; farm_spots: dict; rush_templates: dict; eco_bursts: dict; farm_curve: dict; income_curve: dict; tower_count: dict; book: dict; lines: dict
    @classmethod
    def load(cls, *, dataset: Path | None = None) -> "Priors"
def generate(ctx: SearchContext, belief: Belief, priors: Priors, *, lethal: bool = False, deadline_tick: int | None = None) -> list[Candidate]
def economy_schedules(ctx: SearchContext, priors: Priors, *, n_payouts: int = 6, top: int = 3) -> list[Candidate]
def prune(cands: list[Candidate], ctx: SearchContext, *, cap: int = 15) -> list[Candidate]
def signature(ctx: SearchContext) -> tuple      # plan/candidates.signature moved verbatim (now search/candidates.signature :1397)
```
Generators (each a pure function of ctx + priors; `hold` always first):
* economy: `econ.candidates(...)` moves (farm place at the farm-cluster spot = `priors.farm_spots[map][side]`,
  the pro book's BananaFarm spots nearest the last farm; next tier per farm level; bank chain; withdraw;
  `sell_fund`), the plantation sell-and-rebuy-at-upgrade cycle (SellTower at 0, PlaceTower at `enact_ticks`,
  tiers after), the eco chain (modal set `income_curve.eco_send(curve, r)`, k = `econ.eco_chain(free - reserve,
  0, cost, quota)` at the pro burst gaps `rush_burst.gaps.same` grid), and `economy_schedules`.
* `economy_schedules` (BOSS): states = (cash, income, farms, banks, k payouts); moves per payout `{farm place,
  next tier of one farm, bank chain, withdraw, eco x k, nothing}`; affordability by the closed-form cash at payout
  k (`payout_ticks` from `ctx.state.players[me].income_timer`, income from `eco_value`, bananas
  `farm_rate x collect_rate 0.98`, bank by `bank_round`); dominance (same farm multiset + higher cash);
  score = `value.economy`'s closed form at payout 6; keep `top` schedules as candidates with `checkpoints`.
  Survivability per checkpoint is the evaluator's (§2.4 P1 checkpoints).
* defence: the next tier on every standing non-farm tower on both paths, `priors.tier_paths[(tower, round
  band)]` ordering (built from `pro_tables.placements.stage_tiers_by_round`), new tower of a loadout type at
  the pro spot (`book_pro` k-th spot, only when `lethal` or no tier candidate exists), targeting changes (every
  mode of the tower's `AvailableTargetModes` not current, at most 6), compounds (up to 2 sells + 2 buys, sells at
  offset 0, buys at `enact_ticks`; only when `lethal`), abilities (all ready together), powers (each defensive
  power held, alone), the ability sell-rebuy cycle (`vulnfinder.cycle_candidates` logic moved; jitter the spot by
  `rng.Stream("search.cycle")` within 6 px).
* attack: `templates(round)` of `opponent/sends.py` priced for OUR side at cash levels {free, free + 80 % of
  plantation sales} through `lattice_for_state(..., spacing_options="human", boost_variants=True)`; each with
  `boost in ("none", "exit")` and a `bait` variant (unboosted now, the boosted twin as a follow-up candidate
  generated once his Tower Boost expired, read from `obs.opponent.powers`). `rush:` and `pressure:` are the same
  objects; the evaluator decides.
* pruning: affordability (cash + sales + payouts before the last purchase), duplicate action multisets,
  dominance (same purchases, free actions a superset at no lower cost), then `cap` by kind round-robin.

Acceptance: 5-15 candidates per decision on every positions_v6 row (`tests/search/test_candidates_count.py` over a
50-row fixture), round-1 opening = the loadout's pro line first steps (m21 `supermonkey`: farm first), generator
determinism (same ctx -> same ids and actions), no manual-aim tower ever placed (`loadouts.MANUAL_AIM_TOWERS`).

### 2.4 W6: `bloonsim/search/evaluate.py`, `calibration.py`, `value.py`

```python
# evaluate.py
@dataclass(frozen=True)
class Branch:
    key: str            # "none" | f"type:{name}@q{q}" | "p1" | f"p1@{k}" (schedule checkpoint k)
    kind: str           # "belief" | "p1"
    weight: float       # belief: posterior x draw weight (draws (0.1, 0.5, "u") weights (0.25, 0.5, 0.25)); p1: 0
    type_name: str | None; latency_ticks: int; policy: OpponentPolicy | None; his_plan: RushPlan | None; note: str
@dataclass(frozen=True)
class Outcome: branch: Branch; ours: SideRead; his: SideRead; end_tick: int; ticks: int; leak_tick: int | None; error: str = ""
@dataclass(frozen=True)
class Verdict:          # calibrated (calibration.py)
    p_over_tol: float   # P(real leak > tolerance | fork leak) over the plausible branches, weighted
    leak_p50: float; leak_p90: float
    p_kill_ev: float; p_kill_min: float     # attack: calibrated P(kill) expected / worst branch (the p_inf branch)
@dataclass(frozen=True)
class Evaluation:
    candidate: Candidate; outcomes: tuple[Outcome, ...]
    p1_ok: bool; p1_margin: float           # margin = tolerance - leak_p90 of the p1 branch(es)
    p3_ok: bool; verdict: Verdict
    V: float; score: float; components: "VComponents"
    forks: int; cached: bool = False; flags: tuple[str, ...] = ()   # "budget" | "wall" | "unread" | "fidelity"
@dataclass(frozen=True)
class Budget: forks: int = 150; wall_s: float = 1.5; per_candidate: int = 12
def branches_for(c: Candidate, ctx, belief: Belief, types, *, p1_rush: RushPlan | None, seed: int) -> list[Branch]
def horizon(state, me, gd, tick) -> int           # plan/horizon.horizon moved verbatim (now search/horizon.horizon :247) (2 payouts | 593 | T_blimp, cap 4800)
def evaluate(cands: list[Candidate], ctx: SearchContext, belief: Belief, pool, budget: Budget, *, types, calib: "Calibration", priors: Priors, p_inf: float = 0.1) -> list[Evaluation]
def fork_batch(ctx, jobs: list[tuple[Candidate, Branch]], H: int, pool) -> dict[tuple[str, str], Outcome]   # the plan/forks.fork_all pattern (deleted 2026-11-06): VulnForker(state, him) for attack candidates, VulnForker(state, me) otherwise; set_key = f"{c.id}|{b.key}" (ForkJob.key ignores policy)
```
Rules: branches per candidate = support types x 3 draws (q = 0.1, 0.5 and one seeded u) + the P1 branch (his best
affordable rush from `affordable_rushes`, our side answered by the `"self"` policy), capped at `per_candidate`
(drop the u draws first, then the third type); an economy schedule gets `p1@k` for k in the first three of its
checkpoints. `p_inf` branch = the worst outcome among the q = 0.1 draws (no extra fork). `score = (1 - p_inf) x
E_belief[V] + p_inf x V_worst` with `p_inf` 0.3 for a candidate that sells or sends >= 50 % of free cash, else 0.1
(PLAN §9.1). `p1_ok` iff `leak_p90 <= tolerance(round)` on every p1 branch, tolerance = `rush_profile.rounds[r]
.lives_lost.p75`, 0 from r18 (PLAN §9.2). `p3_ok` iff every belief branch kills and `p_kill_min >= 0.9`. Budget:
the hold and P1 branches first, then candidates in `KINDS` order; at `wall_s` the remaining candidates return
`flags=("wall",)` with the hold's reading. Cache: `ctx.cache[("eval", signature, candidate.id)]` reused within
`decision_period_ticks x 10`; speculation = `prefetch_batches` of the next decision's likely candidates
(`hold`, the chosen one's successor) when the pool is idle.

```python
# calibration.py
SCHEMA = "calibration/1"; BANDS = dataset_tables.ROUND_BUCKETS; FAMILIES = dataset_tables.FAMILIES + ("natural",)
FORK_BINS = (0, 1, 3, 6, 11, 21, 41, 81, 151)        # fork leak bins (lower edges)
class Calibration:
    @classmethod
    def load(cls, path: Path | None = None) -> "Calibration"       # bloonsim/search/calibration.json
    def p_real_ge(self, side: str, round: int, family: str | None, fork_leak: int, L: int) -> float   # side "kill" | "survive"
    def interval(self, side, round, family, fork_leak) -> tuple[int, int]                              # (p10, p90) of the real leak
    def bias(self, side, round, family) -> float
```
`calibration.json`: `{"schema": "calibration/1", "manifest_sha", "positions_version": 6, "n_rushes",
"cells": {"<side>|<band lo>-<band hi>|<family>": {"n", "bins": [lower edges], "p_ge": {"<L>": [per bin]}, "q10":
[per bin], "q90": [per bin], "bias", "mae", "cover80"}}, "pooled": {...}}`; a cell with n < 20 reads the pooled row
of its side. Built by W4 (`archive/tools_2026-11-14/proof.py calibration --fit`): for every positions_v6 rush row, fork the state at
`first_spawn - 1` with the recorded plan (`humanpos.recorded_plan`) under (a) the frozen defender (`KillFinder.run
(plan, ())`), (b) the type sampler (3 draws) and record fork leak vs real `lives_lost`; the natural-round baseline
(`family "natural"`: no sends in flight, `KillFinder.run(None)` to the next round start) likewise.

```python
# value.py
LIFE_VALUE = 50.0
@dataclass(frozen=True)
class VComponents: econ_ours: float; econ_his: float; lead: float; win_scale: float; lives_term: float; resale_ours: float; resale_his: float
def economy(read: SideRead, round_h: int, gd, *, collect_rate: float = 0.98) -> float   # plan/value.economy formula (now search/value.economy :153); resale at 0.8 of sell value
def win_curve(lead: float, round: int) -> float       # bloonsim/search/win_curve.json {"schema": "win_curve/1", "rounds": {"<band>": {"k", "x0", "n"}}}: logistic P(win | lead)
def value(ours: SideRead, his: SideRead, round_h: int, gd) -> tuple[float, VComponents]   # V = win_curve(econ_ours - econ_his) + LIFE_VALUE x (ours.lives - his.lives) / 150
def expected(outcomes: list[Outcome], round_h, gd) -> tuple[float, float, VComponents]   # (E_belief[V], V_worst, components of the EV)
```
`win_curve.json` is fitted by `archive/tools_2026-11-14/proof.py win_curve --fit` from positions_v6 round-start rows (economy lead vs
`result.winner`), per round band; `n < 100` falls back to the pooled band. Acceptance: V differs between the best
and the median candidate by > 0.02 on >= 90 % of the 50-row fixture (the v2 flat-V failure, PLAN §0 cause 1);
`tests/search/test_calibration_lookup.py` (monotone in L and in fork leak), `test_value_components_logged`.

### 2.5 W7: `bloonsim/search/root.py`, `record.py`

```python
# root.py
V_BAND = 0.02; P3_MIN = 0.9
@dataclass
class RootState:          # per match
    regret: dict[str, float]; strategy: dict[str, float]; seq: int = 0; previous: "Decision | None" = None; rng: rng.Stream
@dataclass(frozen=True)
class Refusal: rule: str; candidate_id: str; line: str       # rule in ("inv.farm", "inv.moab_cash", "inv.churn", "inv.power")
@dataclass(frozen=True)
class Decision:
    tick: int; round: int; chosen: Evaluation | None; evaluations: tuple[Evaluation, ...]; refusals: tuple[Refusal, ...]
    how: str                 # "p3" | "p2" | "p2:mixed" | "lethal" | "hold:unread"
    lethal: bool; horizon: int; forks: int; wall_s: float; token: str
    transaction: "Transaction"          # §2.6: the chosen candidate's steps (empty for hold)
    belief_row: dict; lines: tuple[str, ...]; record: dict
def decide(ctx: SearchContext, belief: Belief, pool, *, state: RootState, types, calib, priors, budget=Budget()) -> Decision
def regret_mix(evals: list[Evaluation], st: RootState) -> Evaluation     # candidates within V_BAND of the best score, mixed by positive regret over st.strategy keys = candidate.choice; st.regret[c] += score_c - score_chosen each call
```
`decide` order (PLAN §3E): 1. `generate` + `evaluate`; drop every candidate with `p1_ok False`; if none passes,
regenerate with `lethal=True` (sells of every farm tier allowed, `deadline_tick` = the earliest `leak_tick` of
the hold's p1 branch minus `enact_ticks`), evaluate, choose the fewest `leak_p50` (`how="lethal"`). 2. If any
attack candidate has `p3_ok`, choose the cheapest such (`how="p3"`), its boost schedule as the plan says. 3. Else
the best `score` among P1-passing candidates; within `V_BAND` `regret_mix` (`how="p2:mixed"`); attack
candidates with positive score enter the same ranking. 4. Invariants, logged on refusal: `inv.farm` (a non-farm
placement while farms / tier sum < `farm_curve.rounds[r].{farms,tiers}.p50` floored at 1, unless no
P1-passing candidate without it exists), `inv.moab_cash` (a MOAB-class send above free cash), `inv.churn` (sell
type X and place X within 12 px within `churn_ticks`), `inv.power` (a power while a free targeting change
candidate passes P1 with the same `leak_p90`). Tokens: `make_token / stamp / token_of / verify / clear_tokens`
move from `plan/invariants.py` (deleted 2026-11-06) to `root.py` unchanged; the transaction's step actions are stamped.
An unread hold (every fork errored) is retried once, then `how="hold:unread"` and no transaction.

```python
# record.py
SCHEMA = "search/1"
def record(d: Decision, ctx: SearchContext, belief: Belief) -> dict     # one JSON row
def lines(d: Decision) -> tuple[str, ...]                                # "search: ..." human lines
```
Row: `{"type": "search", "schema", "tick", "round", "seq", "cash", "free", "income", "lives": [me, him],
"belief": belief.row(tick), "candidates": [{"id", "kind", "choice", "cost", "p1_ok", "p1_margin", "p3_ok",
"p_kill_min", "p_over_tol", "leak_p50", "leak_p90", "V", "score", "components": VComponents dict, "branches":
[{"key", "weight", "latency", "lives_ours", "lives_his", "leak_tick", "error"}], "flags"}], "chosen", "how",
"lethal", "refusals": [{"rule", "id", "line"}], "mix": {"band": [...ids], "p": {...}}, "horizon", "forks",
"wall_s", "token", "transaction": tx id}`. Written through the player's log sink (`declog.LogSink.write(dict)`,
the `{"type": "line"}` precedent `live/loop.py:538`) into `dec.jsonl.gz`; the `lines` go to the loop's `echo`.

Tests `archive/tests_2026-11-14/search/`: `test_root_p1_filter`, `test_root_lethal_regeneration_sells`, `test_root_p3_sends_now`,
`test_root_regret_mix_deterministic` (seeded), `test_invariants_logged`, and the pinned regressions (§2.8).

### 2.6 W8: `bloonsim/live/transaction.py`

```python
VERIFY_KINDS = ("tower_placed", "tier", "sold", "targeting", "send_queued", "power_used", "ability_used", "withdrawn", "none")
@dataclass(frozen=True)
class Step:
    action: Any; offset_ticks: int; deadline_ticks: int; verify: str; gap_s: float | None = None   # gap from the previous step's commit (RushPlan.burst for sends; human_timing executor tables otherwise)
    tower_key: tuple[str, float, float] | int | None = None     # what the verify predicate looks for
@dataclass(frozen=True)
class Transaction:
    id: str; token: str; decision_tick: int; steps: tuple[Step, ...]; source: str   # candidate.id
    cancel_on: tuple[str, ...] = ("p1_flip", "p3_flip")
@dataclass(frozen=True)
class StepResult: tx: str; index: int; status: str; t_submit: float; t_input: float | None; t_effect: float | None; reason: str
class Runner:
    """Issues the steps of the active transaction through Enactor.submit(action, tick=, obs=, decision=, early=, gap_s=)
    (always with gap_s: a decision-paced order is never superseded, screen/actuator.py:36-41), verifies each from the
    memory feed (on_frame), never re-issues, never reorders. One active transaction; a new one queues behind it."""
    def __init__(self, enactor, clock, *, timing: dict, ticks_per_s: float = 60.0) -> None
    def start(self, tx: Transaction, obs: Observation) -> None
    def cancel(self, tx_id: str, reason: str) -> bool          # logged; the step in flight finishes, the rest never go out
    def on_frame(self, obs: Observation) -> list[StepResult]   # verify predicates on the Observation; deadline misses -> "failed"
    def active(self) -> Transaction | None
    def poll(self) -> list[StepResult]
def build(candidate: Candidate, decision: Decision, obs: Observation, timing: dict) -> Transaction
def verify_predicate(step: Step, before: Observation, now: Observation) -> bool
```
Predicates (all on `Observation`): `tower_placed` = an own `TowerView` of the type within 3 px of (x, y) not in
`before`; `tier` = that id's p1/p2 at the wanted tier; `sold` = id gone; `targeting` = mode; `send_queued` = a
`SendView(bloonset, camo, regrow)` on `opponent_board.incoming_sends` not in `before`; `power_used` = `uses_left`
down by 1; `ability_used` = the slot's `ready_in` rose; `withdrawn` = `me.cash` up by >= 1. Deadlines: a step's
`deadline_ticks` = its offset + `human_timing.executor` p95 of its gap kind + 60; a burst of 10 sends carries gaps
from `RushPlan.burst()` (ticks / 60). The root cancels the active transaction only when a new decision's P1 or P3
verdict flipped (`cancel_on`), with the reason in `record.refusals`-style lines `tx: cancel <id> <reason>`.

Replaces: `LiveLoop._issue` for every action of a decision (the loop keeps `_issue` for aims and collects); the
`order_key` supersede path is bypassed by `gap_s`; `SearchPlayer.early_submit` (`decision/player.py`, deleted 2026-11-06), the 3 s slip rule and the serial
executor lanes are not used (deleted in W10).

Bench `tools/transaction_bench.py [--sessions e10_match2 ...] [--replay]`: over `act.jsonl` of the 20 sessions,
report per session `{steps, dropped (reason startswith "dropped:"), superseded, submit_to_input_ms p50/p95,
submit_to_effect_ms p50/p95, bursts: [(n_sends, first t_submit -> last t_verified s)]}`; `--replay` drives the
`Runner` with a `FakeEnactor(input_s=0.05, work_s=0.1)` over the session's `dec.jsonl.gz` decisions and reports
the same. Targets (PLAN §3F): submit-to-input p95 < 1 s, 0 steps dropped by supersede, a 10-send burst within 2.5 s.
Tests `archive/tests_2026-11-14/live/test_transaction.py`: no re-issue after a failed verify, cancel leaves the in-flight step,
predicates on synthetic Observations, `gap_s` passed on every submit.

### 2.7 W2: belief fixes (PLAN §3A), each with its pinned test

| # | Fix | File / function | Pinned test (`archive/tests_2026-11-14/live/`) |
|---|---|---|---|
| 1 | his board whole | `live/importer.py` `Importer.update` tower import for the mirror slot (sold towers dropped only on `removed`); `live/declog._board` reads `opponent_board.towers` | `test_belief_board_all_sessions.py`: for every session of §1.6 and every round start, `positions_at(trace, ticks)[t].obs().opponent_board.towers` type counts == the trace frame's live slot-1 towers (the `test_opp_board_m15.py:30-49` pattern), diff rows = 0 |
| 2 | AcePlane never a tower | every count of `opponent_board.towers` without `kind == "tower"`: `speculate.board_hash`, `declog._board`, `economy/opponent_ledger.OpponentModel.towers`, `opponent/interval_belief.py` `_Tower` build; keep `reactions._towers` :104 as the rule | `test_belief_no_aircraft_rows.py` on m5-m9: no `AcePlane` row in `record["state"]["them"]["board"]` at any tick |
| 3 | his cash = mirror + known purchases | `opponent/interval_belief.py` `OpponentBelief.measured_cash` (:25-26) and `opponent_branches.his_cash_parts` (deleted 2026-11-06): cash_est = `synced_opponent_cash` + payouts since the net tick (`memobs.ages()` age, `payout_ticks`) - prices of his `tower_placed` / `tower_upgraded` events since + his `tower_sold` refunds | `test_belief_his_cash_v6.py` on positions_v6 (both players observed): `|cash_est - series sample| <= 100` at >= 95 % of rows (PLAN §3A) |
| 4 | bank balances by model | his side: `econ.BankLedger` :428 applied in `value.features_at` (`plan/value.py`, deleted 2026-11-06, read `t.bank.balance`, empty on an import) and in the new `read_side` | `test_belief_bank_model.py`: m15 his 0-3 at r8, 1-4 at r13: ledger balance within the cap at each round start of the trace |
| 5 | `ability_ready` from the tower | `live/importer.py`: ability timers of both slots -> `TowerState` so `observation._tower_views` :424-429 returns real `(slot, seconds_left)` for own towers; add the opponent's (today `None`) | `test_belief_ability_ready.py` on m17 / m20 at the ticks of each `UseAbility` in act.jsonl: `ready_in == 0` before, > 0 after |
| 6 | rush events from our field | `opponent/belief.events_from` reads `own_field_sends` only; `opponent_branches.his_rush_on_our_field` (kept until W10; deleted 2026-11-06) | `test_belief_rush_events.py` on m5, m8, m17, v2-1: one `ObservedEvent` rush per recorded rush within 12 ticks of its first spawn |
| 7 | aircraft flight state on import | `live/importer.py` `restore_flight` (the v4 aircraft record -> `engine.aircraft.state(c).mode / path_index`) | `test_belief_flight_state.py` on m5-m9: `TowerView.flight_path` of our Ace equals the frame's record at every decision tick |

Acceptance (PLAN §3A): belief-vs-trace diff on tower rows = 0 over all 20 recorded matches; his cash within $100
at 95 % of ticks. Each test skips when the session is absent (`tests/conftest.py:game_data_path` :40).

### 2.8 W9: `archive/tools_2026-11-14/proof.py` and the pinned regressions

`python3 -I tools/venv_run.py . archive/tools_2026-11-14/proof.py <report> [--positions DIR] [--out DIR] [--workers 8] [--limit N]`,
reports under `game_data/datasets/real_matches/reports/<report>.{md,json}` (git-ignored), each with the numbers,
Wilson 95 % intervals and the pass verdict:

| report | over | metrics | pass |
|---|---|---|---|
| `calibration` (`--fit` writes `calibration.json`) | every positions_v6 rush row (kill fork from the attacker's position, survival fork from the defender's) and every natural round with no sends in flight | bias (mean fork - real leak), MAE, coverage of the 80 % interval; per band x family and pooled | bias within +-5 lives, cover80 >= 0.75 (PLAN §4.1) |
| `kill_truth` | every recorded rush that killed / did not | the P3 verdict (`evaluate` on the attacker's position with the recorded plan as the only attack candidate): precision / recall of `p3_ok` vs `died` | precision >= 0.9, recall >= 0.5 (PLAN §4.2) |
| `safety` | every recorded death (positions in the 30 s before) and every survived rush | share of pre-death positions where P1 refuses the defender's actual next spend (`next` of the row, as a candidate) and a P1-passing response existed; share of survived-rush positions where P1 passes the hold | refuses >= 0.8 of pre-death, passes >= 0.9 of survived (PLAN §4.3) |
| `decisions` | every positions_v6 row (all 285 matches, `fidelity.ok`) | agreement of `Decision.chosen.kind` with `next.class`; economy pro-distance per round = `(income - income_curve p50) / p50`; the pinned regressions below | agreement reported; regressions all pass |
| `headless` | 20 matches, `match.pool.run_matches(jobs, workers=8)` with `PlayerSpec(factory="bloonsim.search.player:factory")` (the root as a `Player` with `bind_match`) vs `players.pro.ProReplayPlayer` lines whose rushes are reacted by the type sampler; paired with the previous bot on identical seeds | wins, lives, rounds; Wilson interval of the win share; paired difference | reported (the coordinator's one 8-worker run per wave; never run by fix agents) |
| `win_curve --fit` | positions_v6 round-start rows | the logistic fit per band | writes `search/win_curve.json` |

Pinned regressions `tests/search/test_regressions.py` (each a `(session, tick, expected)` row; the position from
`positions_at`, the decision from `root.decide` with `budget=Budget(forks=60)`; a missing session skips). Ticks
marked `*` are to be read from the session's `reading.md` / `dec.jsonl.gz` by W9 (the PLAN names the match and the
event, not the tick):

| match | tick | expected |
|---|---|---|
| m9 (`e10_match9b`) | t38485 | his Sniper 0-0 is on `opponent_board.towers`; no attack candidate with `p3_ok` (both ZOMG "kills" were held) |
| m14 (`e10_match14_ceramic`) | t24072, t25341, t27096, t28045 | the BFB candidate is not `p3_ok` (Buccaneer takedown type in support) |
| m14 | t33129 | lethal regeneration runs; the chosen candidate sells (`sold_ids` non-empty), `how == "lethal"` |
| m15 (`e10_match15_ceramic`) | the four natural rounds read dead* | hold `p1_ok True` (natural-round calibration), the chosen candidate is an economy candidate |
| m15 | t41055 | an economy candidate is chosen with $25.5k free (no hold) |
| m17 (`e10_match17_ceramic`) | the $870 / $792 kill ticks* | `p3_ok True` for the recorded kill plan |
| m18 (`e10_match18_ceramic`) | the $1,540 kill tick* | `p3_ok True`, transaction has the burst with `gap_s` |
| m19 (`e10_match19_moab`) | t7227, t8704 | chosen is a tier or targeting candidate, not a new tower (14 placements) |
| m19 | t2686 | no candidate sells type X and places X (`inv.churn` logged, never chosen) |
| m21 (`e10_match21_ceramic`) | t9759, t11881, t25741 | a farm candidate chosen while below the farm curve; no non-farm placement |
| v2-1 (`arena_20261106T040549Z`) | t1681, t1743 | hold reads (no "unread"), no farm sale against the Red stream, `p1_ok True` |
| v2-2 (`arena_20261106T043203Z`) | the sell-two-farms tick* | the compound is one transaction (both buys as steps) |
| m21 | t12192 | a `wait`-style purchase appears as an economy schedule step at the next payout |

### 2.9 W10: the swap

The one call site: `LiveLoop._decide` -> `self.player.decide(req)` (`live/loop.py:1395`) with the player built by
`make_search_player` (:762) in `live/run.py` (`live`, `practice`, `arena`) and `loop.run_trace`. Replace with
`bloonsim/search/player.py`:
```python
class RootPlayer:            # the Player protocol (players/base.py:36) + the LivePlayer hooks
    name = "root"
    def __init__(self, gd, *, workers: int, pool=None, log_sink=None, seed: int, echo=None) -> None
    def reset(self, info: MatchInfo) -> None; def bind_match(self, view, index: int) -> None; def warm_up(self, obs) -> None
    def act(self, obs: Observation, urgent: bool = False) -> Sequence[Action]      # = decide(...) then the transaction's first step actions (stamped); the Transaction goes to self.transaction for the loop
def make_root_player(gd, index, info, *, workers=8, clock, pool, log_sink, match_id, seed, echo=print) -> LivePlayer
def factory(spec: PlayerSpec, gd) -> RootPlayer     # match.pool PlayerSpec.factory ("bloonsim.search.player:factory")
```
`LiveLoop` changes: `period_ticks=60` (1 s) with `event` decisions on sends as today; `_decide` hands
`player.transaction` to a `transaction.Runner` (owned by the loop, `on_frame` called from `LiveLoop.on_frame`);
`_guard_verdict` imports `search.root.token_of / verify`; `think_mode` / `DeadlineForks` / `ThreadRunner` wiring
removed (the root forks on the decider thread; pool waits release the GIL); `budgets.json` windows `loop_act`
(100 ms) replaced by `root_wall` (p95 1500 ms), `tx_submit_to_input` (p95 1000 ms), `tx_burst_10` (2500 ms).

Delete after the §2.8 proofs pass: `decision/player.py`, `decision/thinks.py`, `live/thinker.py`,
`decision/reactions.py` (now `opponent/instant.py`; the board helpers of §1.7 are in `economy/sells.py` and
`maps_ai/placement.py`), `decision/opponent.py` (now `economy/opponent_ledger.py`), `decision/belief.py` (the
interval belief, now `opponent/interval_belief.py`; the memory importer is the belief),
`decision/plan/` (whole package), `decision/econ.py:plan/EconInput/EconVerdict` (now `economy/ledger.py`; keep `candidates`, `next_tier`,
`sell_fund`, `withdraw_*`, `bank_*`, `farm_rate`, `economy_parts`, `rem_*`, `eco_value`, `eco_chain`, `BankLedger`),
`fork/vulnfinder.py` searches (`find_vulnerabilities`, `scan_*`, `fix_*`, `reaction_sets`, `PolicyPlayer`) and
`fork/killfinder.py` searches (`find_kill`, `KillGate`, `GateCheck`, `robust_sets`, `pro_sets`, `save_sets`),
`decision/speculate.py`, `decision/search.py` (now `search/moves.py`), `decision/threats.py`, `decision/verdicts.py`, `decision/decider.py`,
`decision/power_bait.py`, `opponent/humanreact.py` finder glue (keep `fit`, `load_model`, `threat_class`,
`rush_responses`). **Deviation from PLAN W10 ("killfinder.py, vulnfinder.py deleted"):** the fork drivers
`KillFinder.__init__/run/_drive/session/fork/kill_job/horizon_end/_pro_actions/_power_actions` and
`VulnForker.__init__/run_vuln/run_plan/run_econ/plan_job/econ_job/set_eco_stream` (~1,500 lines) are what the
evaluator forks with; W10 moved them to `bloonsim/search/forker.py`, the 2026-11-07 prune to `bloonsim/fork/`.

---

## 3. Shared conventions

* **Ticks.** 60 ticks/s (`constants.DT = 0.016666668`). Engine ticks everywhere in the new modules. Trace frame
  tick `f` <-> engine tick: live importer `ms.tick = frame.tick - offset + 1` (`live/importer.py:11-13`); dataset
  records `sim stamp = record tick - tick_offset` (`trace/dataset.py:23`; replay records: offset 0). Candidate /
  transaction offsets are ticks from the decision tick; payouts every 360 ticks (`plan_timing.payout_ticks`).
* **Coordinates.** Side-local px of the acting side, 240 x 320 (`actions.py:3`); the pro book is per (map, side);
  a position on the other side is mirrored by route coordinates (`maps_ai/probook.mirror_point`).
* **Ids.** Engine tower ids in candidates / transactions / rows; placement ordinals only inside `inputs/*.json`.
  Candidate ids `f"{kind}:{choice}[:{variant}]"`; transaction ids `f"t{tick}d{seq}"`; type names snake_case.
* **Money.** The engine's cash is float64 (`state.py:45`); prices are multiples of 5 (`replay/record.py:355`).
  JSON data files store money as integer dollars; in-memory arithmetic is float with a 1e-6 slack; never compare
  cash with `==`. V and scores are floats in the win-probability scale (0-1) plus the lives term; a V band is 0.02.
* **Determinism.** No `random`, no `numpy.random` default generator, no wall time in any verdict. Every draw comes
  from `bloonsim.rng.Stream` (`rng.py:118`): `Stream(state=splitmix64((seed ^ fnv1a64(name)) & MASK))` with
  `seed = MatchConfig.seed` headless, `fnv1a64(session id)` live, `name = f"search.<purpose>.<tick>"`
  (`"opponent.latency"`, `"search.mix"`, `"search.cycle"`). Fork records are pure functions of (base, job); budgets
  count forks and ticks, never seconds, except the root's `wall_s` cut, which is logged as a flag (`"wall"`) so a
  replay without the cut is reproducible. `declog.VOLATILE` keys are never compared (`declog.py:58`).
* **Logging.** One JSON row per decision (`search/1`, §2.5) into the decision log sink; human lines prefixed
  `search:` (`search: 12 candidates, 118 forks 940 ms`, `search: cand economy:farm.tier:62:0 $3,500 p1 ok(+4) V 0.531
  score 0.527`, `search: chose ... (p2:mixed)`, `search: inv.farm refused new:MonkeyAce ...`, `tx: ...`); belief
  rows every decision; a refusal is one line, never silent.
* **JSON data.** Git-tracked, rebuilt by builders: the §1.7 tables (`bloonsim/loadout/`, `economy/`, `rush/`, `opponent/`, `search/`), `bloonsim/opponent/
  defender_types.json`, `send_model.json`, `bloonsim/search/calibration.json`, `win_curve.json`; every file carries
  `schema`, `manifest_sha` (the dataset manifest `sha256`, `value_fit.json:3` precedent, now `archive/dead_tables/bloonsim/decision/value_fit.json`) and the build command.
  Git-ignored derived data: `game_data/datasets/real_matches/positions_v6/`, `.../reports/`.
* **Tests.** `opponent/`, `search/`, `live/` (plus `replay/` for the extractor), now under
  `archive/tests_2026-11-14/`; a test that needs a git-ignored session or trace skips
  through `tests.conftest.game_data_path` / `needs_trace`; fixtures of positions are 50-row JSONL files under
  `tests/search/fixtures/` written by `tools/build_positions.py --fixture`. No test runs longer than 5 minutes.
* **No evaluation runs by fix agents** (PLAN §8): unit tests and the `archive/tools_2026-11-14/proof.py` reports only; the one
  8-worker headless run per wave is the coordinator's; nothing else runs matches beside it; never open the game.
* **Workstream ownership of shared files.** W1 owns `replay/`, `trace/positions.py`, `match/actions.py` (the two
  seed fields); W3 owns `opponent/` and the one guard in `vulnfinder.py:961`; W5-W7 own `search/` (`search/boardops.py` was
  never created); W2+W8 own `live/importer.py`, `live/transaction.py`, `live/loop.py` (W10's swap lands
  last). A module not in this list is read-only for everyone until W10.
