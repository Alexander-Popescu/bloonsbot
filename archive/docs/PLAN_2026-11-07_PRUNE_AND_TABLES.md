# Plan 2026-11-07: prune the repo, then rebuild decision-making on live status tables

**Closed 2026-11-12.** Both jobs were executed (log in §3b); after it, the table core became the live default
(fb2c3f6b), RuleCoreV2 replaced the rule port (c1545251) and the table core lost its two live matches. The current
plan is `PLAN_2026-11-12_LEAGUE.md`; the analysis is `REPORT_2026-11-12_STATE_AND_BLOCKERS.md`. §3c below is
superseded.

Two jobs, in order. (Written before execution as the plan the owner asked for.)
`PLAN.md` stays the statement of goals (P1 / P2 / P3, the owner's doctrine in §2); this file replaces its §3-§5
architecture and workstreams and its §7 shrink list once the owner approves it.

Facts below come from a static import-graph inventory and an API inventory taken today on `main` (48cea1d4).
"Reachable" means statically importable from an entry point, not proven to run.

---

## 0. Where things stand (facts the plan depends on)

**Branches and worktrees.**

| ref | state |
|---|---|
| `main` 48cea1d4 | the live stack: `live/` -> `search/` (candidates -> forks -> value -> root) -> `opponent/` -> `live/enact` |
| `rc-build` | 18 commits ahead, 29 files, +11.7k / -2.9k: learned V (`value_model.pkl`), six-family generator with full / half dumps funded by plantation sales, defender types refit with 67 live rush rows, human-paced defender scripts, closed-loop action outcomes. Fast subset 61/61. Two undiagnosed r3 deaths in 6-round games. |
| `rc-a-value`, `rc-c-opponent`, `rc-f-candidates` | merged into `rc-build`; delete after the merge |
| `rc-e-placement` (+ `wt/rc-e-placement`, 35 MB) | merged into main; delete branch and worktree |
| `w9-proofs` | 0 ahead; delete |
| `book-edge-room` | 1 commit, 315 behind (book spots keep the live click's room); cherry-pick or drop (owner question Q2) |
| `.claude/worktrees/agent-*` (3, 269 MB) | ~1,600 commits behind; stale; delete |
| `scratch/`, `wt/` | untracked; delete |

**Code size (lines of Python).** `bloonsim/` 143k; `tests/` 102k; `tools/` 20k. Inside `bloonsim/`: decision 26.7k,
live 26.1k, engine 15.9k, btv 10.4k, trace 10.1k, screen 9.3k, search 6.8k, match 6.4k, fast 5.0k, ui 4.9k, eval 3.4k,
data 3.3k, maps_ai 3.3k, players 2.7k, analysis 2.7k, replay 2.2k, opponent 1.9k.

**What the inventory found.**

1. `decision/` was meant to be deleted in W10 and was not. 32 of its 39 modules are still reachable from the live
   bot, mostly through function-local imports; the live path really uses 15 of them (14.4k lines) for a small set
   of symbols (listed in §1.4). 18 modules (7.6k lines) are reached only through lazy edges that can be cut.
2. True orphans, reachable from nothing: 26 files / 11.3k lines (`decision/actions.py`, `champions.py`,
   `live/gate.py`, `live/lobby.py`, `live/predict.py`, 12 screen-perception files, 7 pygame-app files,
   `analysis/selective_pop.py`), plus `decision/plan/__pycache__` (stale bytecode, no source).
3. Headless-only evaluation stack with no live use: `eval/` (3.4k) plus `decision/{planner,prolines,arena,positions}`
   (3.4k), `tools/evaluate.py`, `tools/diagnose_game.py`, `tools/bench/*`.
4. Every concept exists at least twice: kill finder (3), belief / opponent model (4), opponent typing (2), send
   inference (3), rush enumeration (3), candidate generators (4), value functions (3), planners (3), fork executors
   (6), enactors (6), navigators (4), positions datasets (5), noise (2), config (5), economy (5), players (7).
5. **Live bug:** `search/root.py:269` imports `bloonsim.match.towers.sell_value`; that module does not exist, the
   import is inside `try/except`, so every sale's value reads 0 in the root's sale rule. The real function is
   `engine/towers.py:589` `sell_value`.
6. Docs cite deleted files: `SPEC.md` (plan/forks.py, opponent_branches.py, invariants.py, SearchPlayer),
   `io/README.md` (screen perception), `simulator/ARCHITECTURE.md` (pygame app), `data/PRO_DATA_TO_DEFAULTS.md`
   (78 `decision/` mentions). Eleven docs named in code docstrings no longer exist.
7. JSON with no reader: `decision/value_fit.json`, `eco_stream.json`, `champions.json`, `plans/the_rift.json`,
   `plans/park.json`. Tools named in docs that do not exist: `tools/replay_decisions.py`, `tools/mixture.py`.

**Fork engine facts the new design rests on** (file:line in the API inventory).

- A fork is a `ForkJob` run by `VulnForker.run_plan(ours, his_plan, his_reactions, end_tick, policy=, unbounded=,
  tick_cap=)`; any `MatchState` can be the base, not only the live one (`vulnfinder.py:921-939`). Actions are
  clamped to the clone's current tick. `unbounded=True` gives his excess leak and death fraction.
- Pool: spawn processes over pipes, `GameData` shipped once; the root belief state is pickled once per root and
  cached in each worker (4 roots, 6 bases, LRU); forkers ship as small recipes. Budgets are counted on consume,
  so verdicts are identical on 0 / 1 / 16 workers.
- Cost: 720-tick fork 5-7 ms at r20, 15-20 ms at r30; 3,600-tick blimp fork 35-90 ms; native 140-150k ticks/s
  at r20, 55-60k at r30. The C++ engine holds the GIL, so parallelism is processes only.
- Today's budget per decision: 150 forks, 1.5 s wall, 12 branches per candidate, 25 % reserved for future-death
  forks, 25 % for the top 3 attacks from round 8. Attack set: `max_plans=4` per cash level at two levels (free
  cash, free + plantation sales), eco towers <= 2-2 only. That cap is why the "game" match priced two cheap rushes
  at $4k while a $4,050 regrow-Yellow dump killed.
- A fork returns `PlanOutcome` with a `SideRead` per side (lives, cash, income, uncollected, bank, sell value,
  farm rate, powers left, farms, farm tiers, dead, death tick, defence value), leak tick, excess, truncation.
- Opponent slot: `make_policy(dtype, state, side, gd, ...) -> OpponentPolicy` with `decide(view) -> [Action]`;
  six fitted defender types with per-(round band, threat class) log-normal latency; `Belief.update` tempered 0.5,
  10 % to prior; `support()` = types with p >= 0.05, at most 3.
- Send model: cells keyed (round band, income band, cash band, our lives band) -> p_rush, family shares, size over
  income quantiles, boosted; `plausible_rushes` (p >= 0.05, cost <= min(cash_hi, 9.75 x income)),
  `affordable_rushes`, `rush_distribution`, pro templates at rounds 8 / 13 / 18 / 20 / 23.
- Economy: `econ.py` has farm rate, bank model, remaining payouts; `candidates.EcoModel.upper_bound` is a
  closed-form income bound; V's economy term is cash + 0.98 (uncollected + expired) + bank + income x P_rem +
  farm_rate x R_rem x 0.98 + sell. His cash is an estimate (last 2 s net tick corrected by seen purchases / sells /
  sends); his bank withdrawals are invisible.
- Rush spec: `RushPlan` (sends, spacing, boost in {none, first, mid, exit}, fraction, cost, eco, rbe, family);
  `lattice_for_state` enumerates up to 960 plans (families x fractions 1, 3/4, 1/2, 1/3, 1/5 x 4 spacings x boost
  modes). Prices from `match/sends.quote` with camo / regrow multipliers. Fortified does not exist in Battles 1.
- Live state: one `Importer.update` per snapshot (ring lags 0-2 ticks); `Importer.fork()` builds the engine base;
  decisions every 60 ticks or on a new opponent send.

---

## 1. Job 1: prune

**Rule for every pruning step: behaviour is preserved bit for bit.** The gate is `tools/replay_session.py` re-deciding
the four recorded live sessions (volcano, sprinkler, frozen_river, "game") before and after each merge, decision
records diffed; plus `tools/ci_local.py` and the fast subsets of `tests/search`, `tests/opponent`, `tests/live`.
Deletions of dead code cannot change those records; moves must not either. The sell-value bug (§0.5) is fixed in
its own commit with its own pin, so its record diff is visible and intended.

**Execution model.** Opus agents, one task each, one git worktree each, no sub-agents, Read / Grep / Glob / Edit /
Write tools and single plain commands only, unit tests only (no match runs). I merge each worktree after reading
its diff and running the gate. Three waves; tasks inside a wave touch disjoint paths so they merge cleanly.

### 1.1 Step 0 (mine, before any agent): branch hygiene

1. Merge `rc-build` into `main` (owner question Q1: it is the newest stack and the data assets in §2 depend on it;
   pruning first and rebasing 11.7k lines later would be the expensive order). Fast subset must pass; no behaviour
   claim is made.
2. Delete branches `rc-a-value`, `rc-c-opponent`, `rc-f-candidates`, `rc-e-placement`, `w9-proofs`; remove the
   `wt/` worktree and the three `.claude/worktrees/agent-*` worktrees; `git worktree prune`; `git gc`.
3. `book-edge-room`: cherry-pick if the owner wants the "keep the click's room" rule (Q2), else delete.
4. Delete `scratch/`, `decision/plan/__pycache__`, every `__pycache__` not git-ignored.
5. Record the pre-prune replay_session decision records for the four live sessions as the gate baseline
   (git-ignored under `game_data/live_sessions/<id>/prune_baseline/`).

### 1.2 Wave A: deletions that touch nothing live (5 agents in parallel)

| agent | deletes | also |
|---|---|---|
| A1 orphans | `decision/actions.py`, `decision/champions.py` + `champions.json`; `live/gate.py`, `live/lobby.py`, `live/predict.py`; `analysis/selective_pop.py` (+ its `__init__` re-export); tests `decision/test_actions`, `test_boost_exit`, `test_optype_hooks`, `test_react_cash`, the champions tests, `test_plan_planner`, `live/test_lobby`, `test_memobs_trace`, `test_gate_fixes`, `test_netcash`, `test_hooks`, `tools/test_take_lobby_shots`; `tools/take_lobby_shots.py` | `tools/kill_truth.py` and `tools/match_reading.py` import `live/predict`: port the two functions they use into the tool or delete the tool if `tools/proof.py` already covers kill-truth (agent reports which) |
| A2 eval stack | `bloonsim/eval/` whole (incl. `exploiters/`, `mixtures/`, `opponents/`), `decision/arena.py`, `decision/planner.py`, `tools/evaluate.py`, `tools/diagnose_game.py`, `tools/bench/`, `tests/eval`, the planner / arena tests | cut the bridge edges: `decision/loadouts.py` `_main` (imports `eval.harness`) and `follow()` (imports planner); `maps_ai/book.py` `_sim_main`; `ui/botgame` import of `eval.players`. `decision/prolines.py` stays (it builds `plans/pro` and `income_curve.json`) but moves to `tools/build_prolines.py` with `decision/positions.py` folded into `trace/positions.py` if `match/forks.py` still needs it |
| A3 screen + ui | screen perception: `estimator`, `workers`, `sends`, `synth`, `annotate`, `bench`, `evaluate`, `__main__`, `readers/field`, `hud`, `towers`, `pursuit`; pygame app: `ui/app`, `botgame`, `human`, `replay`, `dev`, `hud`, `ui/__main__`; tests `screen/*` for those modules, `ws6`, `ui/test_ui_botgame`, `test_ui_replay` | keep `screen/{actuator,calibrate,geometry,layout,live,backends,art,imaging,templates,readers/text}` and `ui/{catalog,overlay,table,render,assets}`; rewrite `docs/io/README.md` and the WS6 section of `docs/simulator/ARCHITECTURE.md` |
| A4 btv split | `btv/navigator.py`, `picker.py`, `screenstate.py`, `clickmap.py`, `templates_index.py`, `memscreen.py` and their tests | first split `btv/session.py`: `GuardedBackend`, `StopSwitch`, `SessionLog` (the only live imports) move to `live/session.py`; `btv/` keeps `harvest`, `__main__`, `inproc`, `process`, `session` (harvest-only parts). `trace/dataset.py:231` import of `picker` is rewritten |
| A5 tools + tables + docs | `tools/fit_value.py`, `eco_stream_stats.py`, `decision/value_fit.json`, `eco_stream.json`, `plans/the_rift.json`, `plans/park.json` (after grep confirms no reader), `tools/bench_sim.py` only if `match/scenario.py` has no other user (else keep both) | fix `search/root.py:269` to `engine.towers.sell_value` with a pinned test (own commit); fold `docs/simulator/PERFORMANCE.md` (292 KB) into a 2-page `docs/BUILD.md` (build, exactness / FMA rules, toolchain pin; benchmark history dropped); remove the dead-file citations from `SPEC.md`; strike the eleven missing docs from docstrings |

Gate after Wave A: ci_local, fast subsets, replay_session diff = 0 except the sell-value commit.

### 1.3 Wave B: dissolve `decision/` into owning packages (4 agents, disjoint targets)

The goal is that `bloonsim/decision/` no longer exists. Each symbol the live path uses moves to the package that owns
the concept; the file that moves is the one with the live symbol, trimmed to what is imported. Duplicates die in the
same step. New packages are the ones Job 2 builds on, so the moves are not cosmetic.

| agent | new home | moves in | deletes |
|---|---|---|---|
| B1 `bloonsim/fork/` | `pool.py` (from `decision/forkpool.py`), `forker.py` (`VulnForker`, `KillFinder` from `vulnfinder.py` / `killfinder.py`, trimmed to `run_plan` / `plan_job` / clone hook / unbounded read), `jobs.py` (`ForkJob`, `PlanOutcome`, `SideRead`, `read_side`); `search/forker.py` becomes a 3-line re-export then is removed when callers are rewritten | `decision/executor.py`, `match/parallel.py`, `match/pool.py` (if headless runs do not use `run_matches`; agent verifies), `analysis/_core.run_fork` / `run_jobs` if only tests use them; `killfinder` plan enumeration beyond what `opponent/policy._ability_actions` needs; the `humanreact` / `counters` / `features` / `profiles` lazy edges (those four modules go unless something else imports them) |
| B2 `bloonsim/economy/` | `ledger.py` (from `decision/econ.py`: farm rate, economy parts, bank model, remaining payouts, `BankLedger`, `MOAB_CLASS`), `curves.py` (`income_curve.py` + `farm_curve.json` + `income_curve.json` + `tower_count_curve.json` loaders), `sells.py` (`ECO_TOWERS`, `sell_values`, `ECO_GROUP_SETS` from `reactions.py`), `EcoModel` closed-form bound from `search/candidates.py` | `decision/opponent.py` (OpponentModel cash), `decision/bounds.py`, `decision/belief.py`, `decision/noise.py`, `decision/checkpoints.py`, `decision/sendinfer.py`, `decision/config.py` once `econ` / `declog` / `reactions` lazy edges are cut; `analysis/eco.py` if only tests use it |
| B3 `bloonsim/rush/` | `spec.py` (`RushPlan`, `SendOrder`, `PowerAvail`, `bloon_boost_power`), `lattice.py` (`lattice_for_state`, `upcoming_threat_plans`, from `decision/rushes.py`), `burst.py` (from `decision/burst.py` + `rush_burst.json` + `human_timing.json` readers), `powers.py` (from `decision/power_use.py` + json) | `analysis/sends.py` second `affordable_rushes` (opponent/sends keeps the live one); `decision/rush_profile.json` moves with its two readers |
| B4 `bloonsim/opponent/instant.py` + `bloonsim/maps_ai/placement.py` + `bloonsim/live/declog.py` | `ReactionPolicy`, `ReactionConfig`, `reaction_catalogue`, `upgrades_native`, `DEFENSIVE_CATEGORIES`, `track_point`, `rhs_point`, `IntervalHeads` -> `opponent/instant.py`; `placement_candidates`, `_place_planner`, `players/scripted` footprint helpers (`SPOT_MARGIN_PX`, `SAME_SPOT_PX`, `footprint_for`, `_tower_range`), `search/moves` spot functions and the bad-spot memory -> `maps_ai/placement.py` (the module SPEC named and never created); `declog.py` -> `live/declog.py`; `loadouts.py` + json, `lines.py` + `plans/pro`, `bot_base.json`, `targeting.py` (`NO_TARGET_TYPES`, `tower_options`, `path_offsets`) -> `bloonsim/loadout/` | `decision/behaviour.py`, `nets.py`, `optype.py`, `optype_hooks.py`, `forkprior.py`, `options.py`, `behaviours/*` once `search/moves.load_behaviour` is shown to be unused on the live path (agent reports; if used, the one loader moves to `loadout/`); `RushDetector`; `decision/search.py` (`DefenceCandidate` moves into `search/candidates.py`) |

Each B agent rewrites the imports in `search/`, `opponent/`, `live/`, `tools/`, `tests/` for its symbols only, and
moves the matching tests to `tests/fork`, `tests/economy`, `tests/rush`, `tests/opponent`, `tests/maps_ai`. After
the four merges, `bloonsim/decision/` must be empty; a fifth short task deletes the directory, the `tests/decision`
remnants and updates `docs/data/PRO_DATA_TO_DEFAULTS.md` paths.

Gate after Wave B: as A, with the full `tests/decision` suite re-run from its new homes. Any replay_session diff
other than 0 is a defect in the move.

### 1.4 Wave C: cohesion (3 agents)

- C1 test layout: dropped (Q7 default: the engine test directories keep their names).
- C2 `tools/` by purpose: `tools/build/` (core, dataset, positions, prolines, defence_curve, timing_tables,
  farm_timing_stats, value_rows, train_value, live_rush_rows), `tools/proof/` (proof, replay_session, kill_truth,
  transaction_bench, enact_bench, conformance_report, diff_engines, diff_streams, sweep_towers), `tools/trace/`,
  `tools/replay/`, `tools/dev/` (extract_*, decode_mask, record_frames, analysis_table, live_session_report,
  venv_run, ci_local stays at top). One `tools/README.md` line per tool.
- C3 docs: `docs/README.md` rewritten as the package map (one line per `bloonsim/` package: purpose, entry point,
  tests dir); `PLAN.md` §3-§5 and §7 replaced by a pointer to this file; `SPEC.md` trimmed to the APIs that exist;
  a `CLAUDE.md` at the repo root with the rules of work (no match runs by agents, single plain commands, replay
  gate, entry points), since none exists today.

Gate after Wave C: as B. Expected result: `bloonsim/` ~95k lines (from 143k), `tests/` ~85k, no `decision/`, no
duplicate concept except the two enactor backends (memory, UI) that live needs.

---

## 2. Job 2: the status-table decision core

### 2.1 Shape

```
memory feed ──> Belief (live/importer, opponent/belief)  ──> root state S_t, published every tick
                      │
                      ├──> Ledger          (in-process, closed form, every tick)   ──> ECO table (ours, his)
                      │
                      ├──> OffenceLab      (background forks, continuous)          ──> RUSH table  (our rushes at him)
                      │
                      ├──> DefenceLab      (background forks, continuous)          ──> THREAT table (his rushes at us)
                      │                                                             ──> ANSWER table (our defensive moves)
                      │
                      └──> DecisionCore    (TBD; reads the four tables; 1 s / on event) ──> transaction ──> enactor
```

The labs never wait for a decision and the core never waits for a fork: the core reads whatever rows are current,
each row carrying the tick of the state it was computed from and a confidence. The existing fork pool, forker,
opponent policies, send model, calibration tables and transaction runner are reused; the candidate generator and
evaluator of `search/` are replaced by the labs; `root.py` is replaced by the core adapter.

### 2.2 ECO table (`bloonsim/economy/ledger.py`, extends B2)

One row per side, recomputed every tick without forks:

- cash; income; ticks to next payout; farm book (per farm: tier, payout per cycle, uncollected, sell value, marginal
  payback ticks of its next tier); bank balances (model lower bound; his withdrawals unknown, flagged); sellable
  value split into eco towers and defence towers (per tower sell value from `engine.towers.sell_value`);
- liquid tiers: L0 = cash; L1 = cash + farm sells (plantations first, then every farm tier, then banks); L2 = L1 +
  defence towers in order of least coverage loss (coverage from the ANSWER table's hold row);
- forward economy E(+1, +2, +3 payouts, pro p50 game length) under hold, closed form (`EcoModel.upper_bound`
  generalised to farm / bank / eco-send schedules), both sides; his as an interval from the cash estimate;
- the "eco cost" function the other tables call: `eco_delta(spend, sells) -> ΔE(+3)` so every rush and every answer
  is priced in forward economy, not cash.

### 2.3 RUSH table (`bloonsim/lab/offence.py`)

Rows = every rush we could send now, from the complete dump down:

- funding tier F in {L0, L1, L1 + banks, L2 with each of the k cheapest defence sells}; family in the send
  catalogue (RBG, Yellow / Pink, Black / White / Zebra, Lead, Rainbow, Ceramic, MOAB, BFB, ZOMG, with camo and
  regrow variants where legal for the round); count = floor(F / price) and the 3/4 and 1/2 fractions; spacing
  {allout, human}; boost {none, first, exit} with the bait twin when his Tower Boost is ready. Dominance prune per
  (F, family): the full count plus the two fractions only. Expected 150-400 rows per state.
- Each row is forked on his field, unbounded, under branches: belief support types x latency draws (q0.1, q0.5,
  q0.9), the instant best responder (his cash + his sells at zero latency, the p_inf branch), and "no reaction".
  Outputs per row: cost, funding tier, our `eco_delta`, P(kill) calibrated (belief-weighted), P(kill) under the
  worst branch, E[his lives lost], E[his forced spend and sells], first-leak tick, confidence = (branches done,
  calibration bin count, staleness ticks), base tick.
- Scheduling is a priority queue over rows: first the dominant row per family per funding tier; then rows whose
  inputs changed (his board, our liquid crossing a price step); then rows near P(kill) 0.5; then stale rows.
  A full refresh at r20 is about 300 rows x 5 branches x 15 ms / 8 workers = 3 s; at r30 ~8 s; so rows are
  refreshed incrementally and the table is never empty after the first second.

### 2.4 THREAT and ANSWER tables (`bloonsim/lab/defence.py`)

Rows of THREAT = his plausible rushes now and at +1 / +2 payouts: `plausible_rushes` and `rush_distribution` from
the send model, the pro templates at their rounds, and his complete dump at his liquid tiers (cash estimate, plus
his farm sells) at the send model's probability for "all-in". Each row: p(r), family, size, boost, cost to him.

Rows of ANSWER = our defensive moves, priced: hold; next tier(s) on each tower, both paths, as 1- and 2-tier chains;
new tower of each loadout type at the pro spot plus its first tiers; targeting changes; abilities; powers; every
one of these also in a sell-funded version (farms in order of latest payback first, then banks, then defence towers);
compounds of two. Powers carry a future cost (remaining uses x the pro usage value for the round from
`power_use.json`) so they are never free, which is the history's lesson on round-1 powers.

The grid answer x rush is forked on our field with the answer applied at enact latency and the rush at its own
boost / spacing; his side runs the sampled defender type (he may Tower Boost). Outputs:

- THREAT row: P(death | hold), P(death | best answer), best answer id, lives lost under hold (calibrated interval).
- ANSWER row: cost; sells; `eco_delta`; P(death) against the current board with no rush (natural rounds, the m15
  class); P(death) over the p-weighted THREAT rows (this is P1 of the answer); expected lives lost; and three
  ranks: survive-now, survive-expected-rush, net-eco (best `eco_delta` among rows that pass the P1 floor).

Scheduling: hold x every THREAT row first (that is P1 of doing nothing and is what the core needs most), then the
cheapest answers against the rows where hold dies, then by value of information. Answers whose post-apply board
signature matches a computed one reuse its forks.

### 2.5 Table store and record (`bloonsim/lab/store.py`, `bloonsim/lab/scheduler.py`)

- One `TableSet` snapshot (schema-versioned, immutable) published by the lab supervisor; the core reads the latest
  by reference. Transport: the labs run inside the existing pool processes (they already cache the belief state
  per worker); the supervisor thread owns the priority queues and the tables; publication is an in-process swap.
- Worker split: measured, not assumed. Default 6 workers to labs, 2 to the core's own verification forks, on the
  8-worker live default; the pool gets two lanes so a core request pre-empts lab jobs.
- Every decision record (`search/1` schema extended to `tables/1`) embeds the table versions it read and the top 20
  rows of each table, so `tools/replay_session.py` can re-run the labs from a session's snapshots and diff the
  tables against what the human then did. The per-match log of tables is the analysis input for post-match waves.

### 2.6 DecisionCore (`bloonsim/core/`), TBD by design, with a first adapter

The core is an interface: `decide(eco, rush, threat, answer, belief, obs) -> Decision | None`, where a Decision is a
list of table row ids (an ANSWER row, a RUSH row, an economy move) that `transaction.build` turns into inputs. The
first implementation is a straight port of today's root rules onto the tables so the pipeline is live and
testable end to end before the owner designs the real core:

- P1: the hold row's P(death) over THREAT > 2 % -> take the best ANSWER row by net-eco among those under 2 %;
  if none, the lowest P(death) row including sells (the lethal-state rule, now a lookup).
- P3: the RUSH row with the best E[his lives lost] whose calibrated P(kill) >= threshold under the belief and under
  the worst branch, with `eco_delta` priced; else no attack (no proxy "pressure" EV; the history shows every
  proxy produced spam).
- P2: among P1-passing economy moves (farm, tier, bank, eco send chain) the best ΔE(+3), with the owner's priors
  as candidate ordering, never as gates.
- Later (owner's stated next step): the pro-strategy layer from the datamined games sits on top of the same tables.

### 2.7 Validation without a live match

1. Offline replay of the four live sessions: run the labs from each recorded snapshot; assert the RUSH table on the
   "game" match at r12-13 contains the $4,050 regrow-Yellow dump with P(kill) in [0.5, 0.7]; assert the ANSWER
   table on volcano shows Chipper MOAB tiers ranked first when BFBs arrive; assert the sprinkler farm sales rank
   below cash-funded answers by net-eco.
2. Proof tools re-expressed over tables: kill-truth (RUSH rows vs recorded rushes that killed), safety-truth
   (hold row's P(death) vs recorded survivals) on the 285 replays' positions_v6; targets stay those of `PLAN.md` §4.
3. Headless: one 8-worker run per wave by me against the recorded pro opponent with labs on; measure table refresh
   latency, core wall time, forks per second, pool contention. Budget honours the ten-minute rule.
4. Pinned unit tests: scheduler priority order; dominance prune; `eco_delta` closed form vs a forked ledger;
   store immutability; record round-trip.

### 2.8 Workstreams

| # | workstream | owner | depends on | size (agent-days) | acceptance |
|---|---|---|---|---|---|
| T0 | Job 1 complete (§1) | Opus x12, Fable gate | - | 4 | gates in §1 |
| T1 | Ledger + ECO table + `eco_delta` | Opus | B2 | 2 | closed form within 2 % of a forked ledger on 50 positions |
| T2 | Rush enumeration from the complete dump down (`rush/enumerate.py`) | Opus | B3 | 1 | the "game" r13 dump is enumerated; row counts within budget |
| T3 | Answer enumeration (priced, sell-funded, compounds, powers priced) | Opus | B1, B4, T1 | 2 | volcano BFB answers enumerated incl. Chipper tiers |
| T4 | Lab scheduler + store + two-lane pool | Opus | B1 | 3 | pre-emption test; refresh latency measured at r10 / r20 / r30 |
| T5 | OffenceLab | Opus | T2, T4 | 2 | §2.7.1 RUSH assertions |
| T6 | DefenceLab (THREAT + ANSWER) | Opus | T3, T4 | 3 | §2.7.1 ANSWER assertions |
| T7 | Core interface + rule adapter + record `tables/1` | Opus | T1, T5, T6 | 2 | replay_session on the four sessions runs end to end |
| T8 | Proofs over tables | Opus | T7 | 2 | §2.7.2 numbers reported |
| T9 | Live loop swap: `search/candidates`, `evaluate`, `root` deleted; loop calls the core | Opus | T7, T8 | 1 | headless run §2.7.3; fast subsets green |
| T10 | Owner's core design (TBD) and the pro-strategy layer | Fable design, Opus build | T9 | open | owner's verdict on live matches |

Critical path T0 -> T4 -> T5 / T6 -> T7 -> T8 -> T9: about three weeks of agent time with T1-T3 in parallel to T4.

---

## 3. Owner answers (2026-11-07) and how they change the work

- **Q1 rc-build.** "Test it; it seemed not an improvement, which is why we skipped it." -> Step 0 runs the paired
  headless test (main vs rc-build, same maps and seeds, 15 rounds, scripted opponent, one burst of 8 single-worker
  games). rc-build is merged only if it wins at least as many games and loses none that main wins; otherwise its
  data assets (`live_rush_rows.json`, the refit `defender_types.json` / `send_model.json`, `value_model.*`,
  `tools/live_rush_rows.py`, `build_value_rows.py`, `train_value.py`) are cherry-picked as files and the branch is
  archived.
  **Result 2026-11-07 (one burst, 8 single-worker games, `--p0 search --p1 scripted --max-round 15 --seed 1`):**
  main 4-0 (park, interchange, yellow_brick, offside all won at r3, scripted opponent at 0 lives); rc-build 2-2
  (park W r4, interchange W r4, yellow_brick L r3 at 0/50, offside L r3 at 0/46). Not merged. `live_rush_rows.json`
  and `tools/live_rush_rows.py` are taken as files; the learned-value files go to `archive/learned_value/` in
  Wave A; the branch is kept until the archive commit lands, then deleted.
- **Q2 book-edge-room.** No answer; default: drop (the live spot code is being rewritten in `maps_ai/placement.py`).
- **Q3 unused features are archived, not deleted.** "Unused features should be saved in their own folder so the
  work is not lost." -> Every Wave A / B "delete" of a feature (eval harness, screen perception, pygame app, btv
  recorder, decision planner / prolines / arena, bench tools, dead tables) becomes a `git mv` into
  `archive/<feature>/` at the repo root, with the matching tests under `archive/<feature>/tests/` and a one-line
  `archive/README.md` entry (what it was, last commit it ran in, what would be needed to revive it). `archive/` is
  excluded from `pyproject` packaging, from `tools/ci_local.py` and from pytest collection. Pure duplicates of a
  concept that survives elsewhere (re-exports, a second `affordable_rushes`) are deleted, not archived.
- **Q4 cores.** "The bot can use all cores on the machine." -> the lab pool defaults to `os.cpu_count()` workers
  live, two lanes (labs, core); the 8-worker cap stays for offline evaluation bursts while agents are building.
- **Q5 powers.** Tower Boost is used when needed to survive (it is an ANSWER row, chosen when the hold or the
  cash answers fail P1 and it passes). Bloon Boost is used when the boosted RUSH row kills, or when it is a big
  rush that forces him to spend a lot of economy (sell farms, buy tiers): the RUSH row carries E[his forced spend
  and sells] in forward-economy terms, and the core sends a boosted non-kill rush only when that forced loss exceeds
  our own `eco_delta` by a margin. Powers are never free: each row prices the use at its future value.
- **Q6 rush scope.** MOAB-class included from the first legal round; "for rushes and defences on both sides
  consider everything, especially the targeting behaviours seen in pro matches." -> the RUSH and THREAT enumerations
  cover every family, modifier, spacing and boost mode; the ANSWER enumeration and the defender-type menus include
  targeting changes (first / last / close / strong, and the pro patterns from the dataset: strong on the MOAB tower
  when a blimp is sent, last for leaking ceramics, first on camo-lead answers) as priced rows; T3 mines the
  (round, rush family, tower, targeting) response table from the pro rush rows so both labs use the same priors.
- **Q7 test directories.** No answer; default: leave the names (Wave C1 dropped).

---

## 3b. Progress log

- **2026-11-07 Step 0 done.** rc-build tested 2-2 vs main 4-0, not merged; branches and worktrees cleaned;
  `CLAUDE.md` written; live rush rows taken.
- **2026-11-07 Wave A merged (A1-A6).** Archived under `archive/`: `screen_perception/` (12 modules), `pygame_app/`
  (7), `orphans/` (actions, champions, lobby, selective_pop, kill_truth, take_lobby_shots), `btv_recorder/`
  (navigator, recorder session, recorder CLI), `eval_harness/` (eval/, arena, planner, evaluate, diagnose_game,
  prolines evaluate, loadouts.follow), `dead_tables/`, `learned_value/` (from rc-build), `docs/simulator/PERFORMANCE.md`
  (folded into `docs/BUILD.md`). Kept on purpose: `live/gate.py` (importer-fidelity yardstick), `live/predict.py`
  and `tools/match_reading.py` (post-match reading), `btv/{picker,screenstate,clickmap,templates_index,memscreen}`
  (live and dataset build use them), `tools/bench/` (engine grid tests), `plans/the_rift.json` / `park.json`
  (hashed into behaviour stamps), `python -m bloonsim.screen calibrate|doctor|capture` (rebuilt from kept modules).
  Opponent scripts moved to `bloonsim/players/opponents/`. New `bloonsim/live/session.py`. Bug fixed: root's
  `sell_value` import (`search/root.py`), pinned. Gate: `tools/prune_gate.py` (10 ticks x 5 sessions, 48 forks,
  deterministic; two sessions of 2026-11-06 have no search rows) -> `compare base_bbeff39a waveA_main`: 0
  differences.
- **2026-11-07 Wave B1-B3 merged.** New packages: `bloonsim/fork/` (pool, vulnfinder, killfinder, forker, inline;
  `search/forker.py` gone), `bloonsim/economy/` (ledger, curves, sells, checkpoints, opponent_ledger + farm /
  income / tower-count curves), `bloonsim/rush/` (lattice, burst, powers + rush_profile / rush_burst /
  human_timing / power_use tables). `match/parallel.py` and `match/pool.py` kept (analysis and positions use them).
  Gate `compare base_bbeff39a waveB_fork_econ_rush`: 0 differences.
- **2026-11-07 Wave B4 merged.** `bloonsim/opponent/instant.py` (the instant ReactionPolicy, out of
  `decision/reactions.py`), `bloonsim/maps_ai/placement.py` (placement candidates, spot planner, pro / farm / bad
  spots), `bloonsim/loadout/` (loadouts, lines + plans/, bot_base, targeting), `bloonsim/live/declog.py`. Gate
  `compare base_bbeff39a waveB_all`: 0 differences.
- **2026-11-07 Wave B5a merged:** `bloonsim/behaviour/` (spec, config, nets, optype, optype_hooks, forkprior,
  options + behaviours/); `plan_timing.json` to `search/`. Every module proved live-reachable; nothing archived.
- **2026-11-07 Wave B5b merged (13 commits, one per module):** `opponent/{cash_model (+bounds.json),
  interval_belief, belief_noise, sendinfer, humanreact (+json), counters (+counters/)}`, `fork/features`,
  `rush/profiles`, `trace/position_records`, `loadout/prolines`, `DefenceCandidate` into `search/moves`, the
  `reactions` shim removed. Every module proved live-reachable; nothing archived. `bloonsim/decision/` is down to
  one docstring (C3 deletes it). Gate `compare base_bbeff39a waveB5_all`: 0 differences. (The first B5b attempt
  stalled for an hour with no commit and was stopped; the retry committed per module.)
- **2026-11-07 Job 2 started in parallel.** T1 merged: `economy/eco_table.py` (EcoRow, eco_row/eco_rows,
  eco_delta; closed form within 1.4 % of hold forks at +1/+2/+3 on 8 boards x 2 sides; gaps documented: fork
  read_side counts expired bananas without the multiplier, CLEAR_S, SHOT_LAG_TICKS). T2 merged:
  `rush/enumerate.py` (RushSpec, FundingTiers, enumerate_rushes; 36 / 400 / 400 rows at r5 / r13 / r25; on the
  recorded "game" match at r13 it contains the 32 x regrow-Yellow $4,320 dump; MOAB-class from the first legal
  round). T3 merged: `lab/answers.py` (AnswerSpec, enumerate_answers, apply_answer, board_signature, power
  pricing = pro cash-on-hand at a power use x max_uses / uses_left so the last use is dearest, TARGETING_PRIORS
  first cut; 35 / 55 / 71 rows at r5 / r13 / r25). T4 merged: two-lane `fork/pool.py` (core before lab, reserve
  workers, `workers="all"`; core determinism unchanged), `lab/store.py` (TableSet / TableStore, schema tables/1),
  `lab/scheduler.py` (LabJob / LabScheduler, dirty > uncomputed > overdue > boundary > stale; measured with 2
  workers: 57 lab forks/s, a core batch pre-empts within 35 ms).
- **2026-11-07 Job 1 complete (C3 merged):** `bloonsim/decision/` deleted, `tests/decision/` dissolved into the
  package test dirs (helpers in `tests/helpers/`, fixtures in `tests/fixtures/decision/`), `docs/README.md` is the
  package map, `PLAN.md` §5 / §7 point here, SPEC and PRO_DATA_TO_DEFAULTS paths updated. Not done from §1.4:
  C2 (tools/ by purpose; `tools/README.md` documents them instead), test renames (Q7). Final checks:
  `tools/ci_local.py` 2,286 passed (one wall-clock allow-list entry added for `lab/defence.py`); gate
  `compare base_bbeff39a job1_final`: 0 differences.
- **2026-11-07 T5 and T6 merged.** `lab/offence.py` (OffenceLab: RUSH rows with p_kill / p_kill_worst /
  e_his_lives_lost / e_his_forced_spend / eco_delta over belief types x latency q0.1/0.5/0.9 + instant responder;
  measured 400 rows x 11 forks in 25 s with 2 workers, 179 forks/s), `lab/defence.py` (DefenceLab: THREAT rows
  from plausible / template / his-dump rushes at now/+1/+2 with the send-model mass split by size; ANSWER rows with
  p_death_natural, p_death_expected = P1, three ranks; measured 12 THREAT x 58 ANSWER rows, 559 forks, 5 s with 2
  workers), `lab/common.py`. **Two findings for T8:** (1) the shipped kill calibration caps per-branch P(kill) at
  0.31 in rounds 11-15 (0.48 for kill_all), so no RUSH row can read >= 0.5 there until the table is refit on the
  labs' branch set; (2) `search/evaluate.py` passes `RushPlan.family` (a tuple) as the calibration family, so the
  live P1 always reads the pooled survive row (0.15 vs 0.02 for a Blimp death at r16-20); the labs reproduce it
  under `calib_family="evaluate"` and read the real cell under `"send_model"`. **Limitation:** forks on our field
  have one policy slot (ours), so his Tower Boost is not modelled in the THREAT / ANSWER forks (strict xfail).
- **2026-11-07 T7 merged.** `bloonsim/decision_core/` (not `core/`: `bloonsim/core.py` is the engine core
  selector): `interface.py` (Decision, DecisionCore protocol), `rules.py` (RuleCore: P1 from the hold ANSWER
  row, P3 from RUSH rows with p_kill >= 0.5 / 0.4 and worst >= 0.3 or forced spend >= 1.5 x |eco_delta| for a
  boosted row, P2 = best eco_value; L2 defence-sell rushes refused; regret mixing, the five invariants and the
  committed-rows cut not ported), `runner.py` (LabRunner), `record.py` (tables/1), `economy/moves.py`
  (EconomyMove, eco_gain / eco_value), `tools/replay_session.py --core tables`. Replays: volcano t23400 r20: the
  blimp THREAT rows read P(death | hold) 0.69 and the best ANSWER is the Chipper 3-2 MOAB-path tier, P(death)
  0.008, chosen by the core (the owner's m-volcano verdict reproduced); game t14200 r13: the regrow-Yellow dump
  exists but reads p_kill 0.07 under the shipped calibration (rank 85 of 400). Full refresh in process: 101 s at
  r13, so the live mode must run the labs continuously on the pool (T9). Gate t7_check: 0 differences.
- **2026-11-07 T8 merged** (`tools/proof.py tables-kill-truth | tables-safety-truth | tables-calibration --fit`,
  `lab/calibration_tables.{py,json}`, 256-rush samples at 8 workers, ~3 min each). **Findings that decide the
  core's design (T10):**
  - Kill side: the labs' RAW branch death fraction is the best kill predictor (precision 0.72 / recall 0.62 at
    0.5, Brier 0.18) against the old frozen-defender fork (0.52 / 0.77, Brier 0.32). Every calibrated table
    destroys recall: packaged 0.02, refit 0.05 (a rush whose every branch kills really kills 26 % of the time on a
    uniform sample, 44 % at r11-15). The lab's no-drain rule alone cuts recall 0.62 -> 0.30. The refit rush-level
    row is well calibrated held-out (0.43 -> 0.41, Brier 0.06) but reaches 0.5 rarely. Branch agreement is flat
    (instant responder 0.13 best; latency q0.9 worst). Lives taken: MAE 23.8, bias +1.
  - Safety side: the DefenceLab hold fork with our self policy reads within a median of 5 lives of the real loss;
    packaged table survived-pass 0.845 / died-flagged 0.716 (tuple-family key) and 0.810 / 0.761 (real family);
    the refit table 0.51 / 0.94 (too strict); the oracle (engine with his recorded inputs) 0.92 / 0.94: the
    remaining error is our self policy vs his actual answer, not the engine.
  - Consequence for RuleCore: P3 on the calibrated p_kill at 0.5 never fires; the honest signal is the raw death
    fraction plus the expected lives taken, priced by eco_delta (a drain-and-kill rule, as PLAN §2 P3 says), with
    the calibrated row as a confidence, not a gate. P1 should keep the packaged survive table keyed by the real
    family (the tuple-key defect) until a better self-policy model exists.
- **2026-11-07 T9 merged.** `decision_core/player.py` (TablesPlayer, a RootPlayer subclass: belief, bananas,
  cadence and events inherited; LabRunner incremental mode with a background lab thread on `workers="all"`
  live and a 1 s lab budget per decision headless; held back on a missing / stale hold row unless lives are
  falling; rows older than the last action never decide), `python -m bloonsim --p0 tables --workers N
  --lab-budget-s S --record-tables PATH`, `bloonsim.live.run ... --core tables` (default stays `search`),
  `tools/tables_log.py`. Search mode byte-identical: gate t9_check 0 differences. **Headless, 4 workers, 15
  rounds, scripted opponent:** park L r3, interchange W r4, yellow_brick L r3, offside W r3 (the search core:
  4-0 at r3). Cause, for T10: RuleCore buys no defence while the hold passes the 2 % floor (park: zero towers
  all match; by r3 the lives drain and add-only answers inherit the hold's reading, so "hold" wins the lethal
  pick); boosted forced-spend rushes already at r2; a stalled send queue held eco sends 1,000 ticks; power
  answers re-chosen on consecutive ticks. Not ported: committed-rows cut, threat pre-emption on his send, the
  unread-hold retry, regret mixing, invariants.

### 3c. State at the end of the unattended session and what the owner decides next

Built and merged, all gate-neutral for the search core: the prune (Job 1), the four tables and both labs, the
scheduler and two-lane pool, the rule-port core, the tables/1 record, the offline replay, the proofs and the
switchable tables mode. The live bot still runs the search core by default; the tables core has never played a
real match.

Open for the owner (T10, the core's design, which the owner kept TBD):
1. **Defence under the floor.** The rule port spends on defence only when the hold fails P1 = 2 %. The headless
   losses show the floor is met with zero towers early and then lost in one round. The ANSWER table already
   carries p_death_natural, e_lives_lost and the three ranks; the core needs a rule for *pre-emptive* defence
   priced by eco_delta (e.g. buy when the cheapest answer's eco cost is below the expected lives lost x the
   lives price, or follow the pro tower-count curve as a prior), not a gate.
2. **The kill signal.** T8: the raw branch death fraction (Brier 0.18) beats every calibrated table; the no-drain
   rule and the packaged caps kill recall. P3 should read the raw fraction plus E[his lives lost] and the forced
   spend, with the calibrated row as confidence.
3. **His reactions in our-field forks.** One policy slot per fork; his Tower Boost is not modelled in the THREAT
   / ANSWER forks. Needs a two-policy fork (engine work) or a scripted boost injected into the rush plan.
4. **Live run.** `bloonsim.live.run arena --core tables` on the owner's go, one match, a fresh analysis agent on
   its tables/1 log (`tools/tables_log.py`) and `tools/replay_session.py --core tables` on its ticks.
5. **Deletion of the search stack** (`search/candidates`, `evaluate`, `root`, `player`) only after the tables
   core beats it on the paired headless set and the owner's live verdict.

## 4. Rules of work for this plan

The operating rules, including the exact command shapes that run unattended in auto mode, are in the repo root
`CLAUDE.md` (every agent reads it). Observed 2026-11-07: auto mode blocks an unlisted action with a reason rather
than prompting; an edit of `.claude/settings.local.json` is blocked as self-modification; `git mv` and `git rm`
inside the repo pass; worktrees live under `wt/` so agent edits stay inside the working directory. As `PLAN.md` §8: fix agents touch code and tests only; unit tests only, no match runs by agents; one 8-worker
headless run per wave by the coordinator; single plain commands, no pipes / chains / loops; Read / Grep / Glob /
Edit / Write for files; every real match needs the owner's go; input only through the dylib ring; no manual-aim
towers live. One agent per task, no forking, no sub-agents; every brief repeats these lines.
