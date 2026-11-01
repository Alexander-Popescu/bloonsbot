# Plan of action (2026-10-19): foundation first, then training only

Status: scoped, no implementation started. Base: main `bf0ade2`. User decisions 2026-10-19: a learned policy may
choose among gate-approved options on the eco margin; torch for training, numpy-only inference in play; league
generations may use unattended machine time scheduled by the coordinator. Order of work (user): **finish every piece
of tooling, simulation accuracy and optimisation first, so that afterwards the work is purely training.**

The vision and the detailed designs live in the two scoping docs and are not repeated here:
- `docs/ACTION_SPACE_SCOPING_2026-10-19.md`: the action / query / behaviour layer, decision and fork logs, batch
  forker, speed targets, the eight `act-*` branches with acceptance tests (goal 2 below).
- `docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`: the training programme (exploiter class, counter table, strategic value
  and macro policy by thinks-off self-play under the vulnerability gate, PSRO league with a distilled champion,
  opponent types, human validation), the `train-*` branches (goal 4 below).

Rules for every agent: `docs/AGENT_RULES.md`. Fable designs, reviews each branch before merge and runs the one
evaluation per wave; Opus 5.5 implements, one agent per branch in `wt/<branch>`. Exact stays exact (engine, verdicts,
fork == live reactions, belief, B4a, the gates); behaviour becomes versioned data.

## Goals

Four goals. Goals 1 to 3 are the foundation and run in parallel where their inputs allow (goal 1 and goal 3 need the
user's recording sessions; goal 2 does not). Goal 4 starts only when 1 to 3 are ticked, and then nothing but training
remains.

**Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §2e, §7.8).** G1 and G2 landed; G3 is the critical path and has waited on the owner's
sessions since 2026-10-22; **G4 is retired** (stages 2, 3 and 5 gave null results: prior saves 1-3 % of forks, policy
ranking at chance, 36 % six-way; no training before a live record exists; ROADMAP D3 / D4 / D11 / D12 retired, the
code kept, the `train-*` docs to be archived under H10); G5 continues as openings + per-round profiles
(`docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §3, §3b). The sequencing table at the end is superseded by
ROADMAP "Review 2026-11-01" (four weeks: owner sessions and data filters; profiles and B8 on the D9 score; lobby
and session automation; E10).

**G1. The simulator is exact to the game and fast enough for training.**
Done when: (a) the Battles-layer economy is verified against real traces: ROADMAP A0 to A14 ticked (income timer, send
cost and eco, round start, boosts, camo / regrow unlock, farm and bank payouts, farm vs eco in Sandbox, the R1 to R8
recordings), `semantics-v1` moved and goldens regenerated under the H4 policy; (b) every tower the loadouts, the
exploiter pool or the human lines can use runs natively or is written down as refused on purpose (C8), and round-30
meta boards reach 100k ticks/s on one core (C9); (c) verdict robustness is measured: the flip rate of planted kill and
hold verdicts across round seeds and start offsets is reported and a margin rule follows from it. User-run parts:
the recording sessions of `docs/ground_truth/RUNBOOK.md`. Agents prepare, diff and fix; unit and trace tests only.

**G2. All tooling is abstracted into parameterizable actions, queries and behaviours, logged, fast, with no change of
play.**
Done when: the eight `act-*` branches are merged in their four waves (log; queries + actions; behaviour; batch, fast,
live, eval): every decision and fork is a versioned JSONL record (option start, gating verdict, termination outcome,
behaviour / compute / opponent-model / engine hashes) that replays byte-equal on 0 and 8 workers; the spend decision
chooses among typed, gated `MacroAction` candidates through the default arbiter with all `tests/decision` matches
digest-equal to `bf0ade2`; behaviour is a data object (`decision/behaviours/*.json` + weights) selectable per bot spec
and by `--ablate`, `bounds.json` keeps only the opponent model; the batch forker labels positions at pool scale with
the same records as play (>= 150 forks/s at r13 on 16 workers); decision-without-think <= 5 ms p50 and the anytime
step fits 0.1 s p50 on 8 workers; harness and live loop drive one `Decider`; the coordinator's single paired
evaluation vs `br` shows the refactor changed no result. Also folded in here, because training consumes them:
`book_sim.json` placements and targeting modes reach play through the `spot_rank` hook (D10), and the FEATURE_QUEUE §3
analysis table reads the decision log.

**G3. The live chain is validated end to end on the real client, offline, before any online match.**
Done when: the memory feed passes the read-only validation on a Training match (E8, `docs/io/LIVE_MEMORY.md` §7) and
the recorder gaps that block live play are closed per the user's decision (armed in matchmaking, low-latency channel,
net-tick and round-ended hooks); the real observation-to-click latency is measured (E1 / E6) and the per-window budgets
of `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` §2.1 are regression tests on the log; the bot completes an offline match
with every action verified (E4) and a private match against the user's second account is played, recorded and diffed
against the bot's own predictions (E5). User-run parts: every session on the real client. Agents prepare the tools,
the dry runs and the tests; no agent ever sends input to an online match.

**G4. Training: the bot becomes unexploitable to the measured limit and ready for ranked play.**
Done when, stage by stage (each stage = one wave, one coordinator evaluation; details and stop rules in the
AlphaGo-methods doc §3): (1) the exploiter class gives champion 0 a measured exploitability per map and side with
Wilson intervals on two search maps and three held-out maps; (2) the searched counter table seeds fixes, reaction
sets, the reserve and the defender model with no verdict change; (3) the strategic value and macro-action policy,
trained by thinks-off self-play under the vulnerability gate, beats the planner line against `br`, `meta` and the
exploiter pool on held-out maps with an interval excluding zero, deaths at rounds 19-23 at least halved, no death to
a rush the finder judged held; (4) five league generations lower the best exploiter's upper bound on held-out maps
while the champion's Elo against the generation-0 pool rises; (5) the opponent-type posterior exploits only on the
eco margin and the D9 human positions agree with the finders on >= 90 % of reproducible positions. Every stage is
re-run after any `semantics-v1` move. Exit: the live ranked record of `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` §1.

## G1 status (2026-10-20, coordinator)

Ten branches merged on main in one day (`sim-flips`, `sim-a-rec`, `sim-a-powers`, `sim-a-audit`, `sim-a-econ`,
`sim-a0-diff`, `sim-a0-cpp`, `sim-c8-towers`, `sim-c9-alloc`, `sim-c8-sales`, `sim-c9-scan`); details per branch in
`docs/ground_truth/PHASE_A_PLAN_2026-10-19.md` §6, `docs/simulator/C8_C9_PLAN_2026-10-19.md` §5,
`docs/simulator/PERFORMANCE.md` §9.14, §10.14, §10.15 and `docs/decision/DESIGN.md` "Verdict flip rate".

- **(a) Economy exact to the game: everything the traces on disk allow is closed.** A0 (timers compared, planted
  errors caught), A4, A6 (G2 = 901, G3 = 720), A9, A14 T3 / T5 done; A2, A3, A7, A8, A10 partly (eco ledger balances
  on three traces, 5 payouts exact on the Training trace). One engine difference was found, verified and ported
  (round-start timer list: `AddTimer` drop, removal tick; `semantics-v1` moved to `450b757`). Everything else the
  traces could test matched the sim. **Open: the two user recording sessions** (S: Sandbox park; P: private match pair)
  close A1, A2, A3 cost, A5, A7, A8, A10 money, A11, A12 and R1-R8 / T8; the recorder is rebuilt (v5, bank balance,
  324 / 324 checks) and the pending tests skip by session name until the files exist.
- **(b) Native coverage and speed.** Engineer 4/x and the Temple crosspath after a sacrifice are native; Heli x/4 and
  Cobra 2/x+ are refused on purpose (no loadout in use reaches them; designs on file). Round-30 meta boards: park
  49.1k -> 53.9k, mine 53.3k -> 59.2k, interchange 51.1k -> 56.4k ticks/s; `dense` 81k -> 89k; zoo 84k -> 89k;
  every digest unchanged. **The plan's wave-1 target (>= 65k at round 30) and the ROADMAP's 100k are not met**, and the
  profile says no further hot-loop item of the recorded list gets there (`C8_C9_PLAN` §2.1).
  **Decision:** "fast enough for training" is measured where training spends its time, not on the round-30 board:
  thinks-off self-play and batch forks (`PERFORMANCE` §10.12: on a pooled match the players, not the engine, take
  40-85 % of the time; round 20 and earlier, where matches are decided, run at 90k-410k). The G1 (b) criterion is
  therefore: every meta board at round 20 >= 90k and at round 30 >= 50k on one core with digests unchanged (met), and
  the training throughput measured by `tools/train_smoke.py` on the merged engine recorded in `PERFORMANCE` (>= 15
  matches/s to round 30 on 16 workers: to be measured once by the coordinator as the wave's evaluation). The second
  hot-loop wave (incremental grid that also drops dead rows from every per-row pass, `C8_C9_PLAN` §2.1) and the
  one-field fork are deferred until a training measurement shows the engine, not the players, is the limit.
  **User decision 2026-10-20: accepted** ("you might need to improve it later but it's good enough"); ROADMAP C9
  ticked at this criterion; measured 22.0 matches/s to round 30 on 16 workers (`PERFORMANCE` §10.16).
- **(c) Verdict robustness measured, rule set.** `tools/bench_flips.py`: redrawing the per-tower RNG flips 25-31 %
  of kill verdicts and 75-83 % of hold verdicts on the planted boards; no lives margin fixes it. Rule (DESIGN): gate
  verdicts vote over 5 forks (reference + 4 RNG redraws; robust kill 5 / 5, held >= 4 / 5 and no death), implemented
  as a `Query` parameter in G2; the live bot reads the true tower RNG from memory (G3, E8 gap).

## G2 status (2026-10-21, coordinator)

Nine branches merged on main in one day, in the four waves of `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §4:
`act-log`; `act-queries` + `act-actions`; `act-behaviour`; `act-live`, `act-eval`, `act-fast`, `act-batch`, and the
follow-up `act-candidates`. Details per branch in the scoping doc's §4 rows and `docs/decision/DESIGN.md` ("Decision
and fork logs", "Queries", "Behaviour", "One Decider for harness and live", "Harness, registry and analysis table",
"Batch forker", "as of act-fast"); the wave's unit gate on the final main is in the last bullet.

- **Records.** Every decision is a `DecisionRecord` and every fork a `ForkRecord` (`decision/declog.py`, §2.5
  schemas) with behaviour / compute / opponent-model / decider / engine hashes; `EvalConfig.log_dir` / `--log-dir`
  write one JSONL per game and player; `tools/replay_decisions.py` replays the fixtures byte-equal on 0 and 8
  workers; log overhead 0.24 % of match wall. `DecisionRecord.candidates` / choice gates were empty after `act-eval`
  found the gap and are filled by `act-candidates` (fixtures re-recorded). Done.
- **Queries and actions.** Twelve query kinds plus the anytime step behind `Query` (`decision/queries.py`), each equal
  to the direct finder call on the planted boards; the verdict vote of G1 (c) is the `rng_samples` parameter (5 in
  the `pool` preset, 1 by default). The spend decision chooses among typed `MacroAction` candidates through
  `PriorityArbiter` (`decision/actions.py`); the five `tests/decision` headless matches (incl. `br` and `planner`) are
  digest-equal to main before the wave (`tests/decision/fixtures/actions_digests.json`). Done.
- **Behaviour.** `decision/behaviours/default.json` (hash `d67d84f9...`) reproduces main's decisions through nine
  hooks; `test_alt.json` changes plan order, prices, eco, fix order, spots and targeting with every verdict and spend
  gate unchanged; `bounds.json` keeps only the opponent model; `book_sim.json` placements and targeting reach play
  through `spot_rank` (D10). Selectable per bot spec `search[:preset][@behaviour]`, `--behaviour`, `--ablate b:<p>`;
  `decision/champions.json` registers champion 0; `tools/analysis_table.py` prints the FEATURE_QUEUE §3 table from a
  log. Open: `hold_value` / `line_proposal` are declared and read by no decision path yet (G4 stage 3 reads them).
- **One Decider.** Harness and live loop construct the player through `decision/decider.py`; a recorded feed gives
  equal records through both (93 decisions, 0 differences); live latency rows carry the decision id. Done.
- **Speed** (`docs/decision/results/bench_decision_8w_quiet.md` for the 8-worker rows, `bench_decision.md` for
  in-process; B3 boards + park r22; DESIGN "As of act-fast"). Decision without think 0.12-0.18 ms p50 (target <= 5:
  met, 30x margin). Anytime step on 8 workers 32-103 ms p50 (target <= 100: met on three of four boards; `farms`
  103.3 ms in the quiet rerun and 102.5 ms re-measured alone on an idle machine after the merge, commit 3d94dbb: a
  real 2.5 % miss on that board, not load; it was 104.6 ms before the wave). The `farms` board is the round-10 park
  position of `tests/decision/test_vulnfinder.py` with four Banana Farms added on our side, powers used up and cash
  0: the heaviest of the four because the opponent's rush lattice against a farm-heavy board is the largest, not a
  late-game board. **Not met as written for `farms`; user decision 2026-10-21: noted and accepted** ("note it and
  accept it"); the same levers as the think overhead below close it. Think Python overhead 9-27 ms p50 on 8 workers and 6-20 ms in-process (the scoping doc's
  <= 8 ms: met only on park r22 in-process; unchanged by the wave within noise, an A/B with the act-fast paths off
  gave the same figures). The caches landed (derived lattice, cross-decision plan cache, catalogue, shared
  signatures, one belief per cycle) but the kill lattice of an ecoing player never hits its cache and the finders'
  set-up plus the pool round trip dominate; `base_sends` still 16-19 per think (every forker ships its own base).
  **Accepted with the farms item above (user decision 2026-10-21)**; the think target is the scoping doc's, not the
  plan's done-when. The levers are a worker-side base recipe in
  `forkpool` and a C++ `enumerate_sends` (G3 live-budget item), and fewer thinks per decision (G4 stage 2), measured
  again there.
- **Batch forker.** `match/forks.py` (`run_forks`, `KillSpec` / `VulnSpec`, phases per unit on an event-loop
  scheduler, `ForkRecord`s with role `batch` and the behaviour hash), `decision/positions.py` (streams, round-bucket
  sampler, replay-to-tick inline and on the pool), `forkpool` `ForkBatch` message (per-job path unchanged),
  `tools/batch_forks.py record | sample | label | bench`. Inline == 3 workers == `find_kill` == `find_vulnerabilities`
  on 2 positions x 4 plans x 2 sets, both lattices (36 forks). Position set `meta256` (256 meta-vs-meta matches on 4
  maps to r30, 1,000 positions over buckets 5-30; data files not committed). The branch's one 1,000-position run
  (`docs/decision/results/batch_forks_meta256.md`): 32,902 forks in 456 s = 72 forks/s with the first scheduler
  (workers 9 % busy, mean 14.6 ms per fork at r13 = ~1,100 forks/s of worker capacity); the event-loop scheduler that
  replaced it measured 333 forks/s at r13 on 8 workers in a seconds-long smoke. **Coordinator rerun on the merged
  main (regenerated set, 1,000 positions, 16 workers): 33,084 forks in 62.0 s = 534 forks/s, workers 92 % busy;
  target >= 150 met** (same results file, second section).
- **No-op in play.** `tools/evaluate.py --bot search --opponent br --max-games 24 --workers 8 --seed 1
  --no-sprt-stop` on main before the wave (`80455c9`) and on the final main (`77f9d4f`): 30 games each, compared game
  by game on winner, reason, end round, end tick, lives and jitter: **0 of 30 differ** (both 20-0-10, bot deaths 10 /
  30, wall 3280 -> 3286 s). `docs/decision/results/g2_noop_eval.md`.
- **Gate on the final main.** `tests/decision tests/conformance tests/live -m "not slow"`: 1460 passed, 21 xfailed,
  one failure (`test_no_nondeterministic_imports`: the new sampler imported `random`, the batch forker `time`), fixed
  in the follow-up commit (the sampler draws from `numpy.random.SeedSequence([seed, match, round, k])`; `match/forks.py`
  joins the wall-clock allow list because it only reports forks/s); `tests/conformance` and `test_batch_forks` green
  after the fix.

ROADMAP: B11's logging requirement ticked as met (status line under B11); Phase D re-headed as G4 (D1 retired, D3 /
D4 re-subjected, D11 / D12 added). Next: G3 (live chain) when the user's recordings exist; G1 (a) economy diffs on
the same recordings.

## G3 status (2026-10-22, coordinator)

Design `docs/live/G3_PLAN_2026-10-21.md`; every agent-side branch merged on main by dd47972: wave 1 `live-ring`,
`live-budgets`, `live-resident`, `live-recorder`, `live-predict`, `live-async`; wave 2 `live-hooks`, `live-warm`,
`live-inputs`; follow-ups `live-netcash`, `live-powerready` (power refusal before the click; one `fork_base()` for
every live fork), `live-cpp-lattice` (native `Lattice._build`). The coordinator measurement is
`docs/live/results/g3_w1w2_2026-10-22.md`.

- **Live chain (agent side).** Shared-memory ring `/btdb_live` (64 x 1 MiB) + frame v6 (`round_end`, `wall_ns`, the
  net-tick record from a real vtable hook; recorder static checks 377/377); importer exact on v6 with the raw
  `NET_SYNCED` opponent cash (= the harness's meaning, 316/316 ticks); deferred thinks on a think thread (the act
  never forks; inline stays byte-equal and the default); resident beliefs and recipes (bases per think 16 -> 0);
  warm-up before the clock (first think prep 205 -> 2.4 ms); memory-verified input layer (`live/actuate.py`:
  OfflineGuard = Training only, rate caps, STOP file, dry run by default; `live/run.py live | probe | replay`);
  budgets as regression checks on the logs (`live/budgets.py`); the E5 diff (`live/predict.py`, `--guest` through
  the match layer's client mode). Dry runs: mine 156 of 158 actions planned + 2 rejected `power_not_ready` (by
  design), swamp 219 / 219, 0 plan errors. Done.
- **Measurement (W1 + W2).** The loop holds its budgets on the four recorded feeds in real time (act p95 6-7 ms,
  frame age p95 15-16 ms, 0 deadline hits, 0 cash-bound violations); determinism 549 decisions / 1468 forks / 0
  differences; the farms anytime step 83 ms (the G2 gap closed). **Two findings:** (1) think results land 2-4x
  later than the harness models (`latency_ticks` 30 / `rush_latency_ticks` 12): periodic p95 42-122 ticks late,
  event p95 18-49 against a budget of 6, so `think_late` / `event_think_late` FAIL on every Battles TV trace; (2) a
  fork with a spec the C++ engine refuses (Heli Pilot 1-1-1-1 `ChangeSubtaskEnabled`, some upgrades; the Cobra tasks
  would too) loses the whole think: 19 of 5657 swamp decisions, 1 of 3600 mine. Decisions: `c10-forks` part 2 and the
  rest of C10 first, re-measure, then set the modelled latencies to the measured live values with the paired
  evaluation (Q4 after that); `sim-native-gaps` enumerates the refused specs and proposes the port and the live
  mitigation.
- **User sessions (user decision 2026-10-22: one integrated run).** The feed watchers (E8) and the dry run + probe
  (E1 / E6) are not run separately: the armed Training run (E4) validates the chain, its latency log covers the ring
  feed and timing, its actuation log every click verified against memory. Before it: screenshots
  `screen_calibration/shot1..4.png` from a Training match (shot1 mandatory), from which an agent builds the real
  client's HUD layout and `calib.json` (there is no calibration today; the bot cannot infer button positions from a
  failed click). Then E5 (private match) with the three §7 decisions (recorder in matchmaking, E5 mode, account B's
  recorder). **Not done: these need the user.**
- **Gate on the final main.** `tests/fast tests/conformance tests/decision tests/live tests/train -m "not slow"`:
  2136 passed, 21 xfailed, one failure from a stale bench cache (`scratch/bench_cache` pickles from 10-18 predate
  `UnknownsConfig.round_timer_list`), fixed in dd47972 (the loaders regenerate a pickle whose config lacks a current
  field).

ROADMAP: Phase E statuses appended (E2's cash-slack item closed, E6 / E7 measured on the recorded feeds, E8's agent
side done, E1 / E4 / E5 waiting on the user). Next: the user's screenshots and the armed Training run; meanwhile C10
(`c10-forks` part 2, `c10-tasks`) and the native-gap port; G4 stage-1 run after the user's §7 answers.

## G4 status (2026-10-23, coordinator)

Design `docs/training/G4_PLAN_2026-10-21.md`; waves 1 and 2 merged on main (`train-belief-start`, `train-infer`,
`train-exploiters`, `train-noise`, `train-prior`, `train-counter`, plus `train-human`); the modelled think latencies
set to the live p95 first (ce56a32; the realistic baseline is 15-0-15 vs `br`, `docs/decision/results/latency_eval_2026-10-22.md`).

- **Stage 1 (exploiter class v0 + baseline exploitability of champion 0): done 2026-10-23.** Reduced from §5.1 at
  the user's time cap and run on 8 workers (half the cores): the search 4 generations x 8 mutants on park + the_rift
  with the top 2 confirmed on 12 games (`docs/training/results/stage1_search.md`, about 3.6 h); the measurement 15
  members x 5 maps x 20 games, the top 2 replayed to 60 (`docs/training/results/stage1_exploitability.md`, about
  11 h, commit 9d87cf1, seed 7). Champion 0's exploitability: the worst member is the 10x-budget kill finder
  (`br_10x`) at 57 % [44, 68] over 60 games; every other member is at or below 55 % on 20 games, the scripted
  checkpoint banker 0-20. Map and side matter more than the member: hydro_dam is the weak map (`br_10x` 11-1
  there, 6-0 on side 1, kills at rounds 19-21 by boosted spaced Zebra + MOAB and boosted spaced BFB) and park side 1
  falls to the trigger-on-boost rusher 4-0; offside is the strong map (most members 0-4). No kill fell in the
  round-4 or round-12-13 windows: every first lethal round is 11-23 (median 18-23) and the kills land in rounds
  19-32. The two searched genomes did not generalise: `xs_g1_8` (`br_10x` with 2 instead of 4 payouts in the kill
  curve) played all 60 games identically to `br_10x` (the reserve never changed a decision; the pool carries a
  duplicate, excluded from the stage-2 mixture) and `xs_g3_8` (bank rounds 11-13 with its own line) is 55 % [34,
  74] on 20 games with 0-4 on offside. Done-when met: the table exists on the 2 search + 3 held-out maps and every
  measured member carries `champion_id` 0 (`exploiters.json` stats committed). Training data for stage 2:
  `docs/training/data/stage1/stage1.{positions.jsonl,streams.pkl}` (94 MB, git-ignored). No champion change.
- **Stage 2 (counter table + ordering surrogate, §5.2): code done, runs not.** The label run was started on the
  12 000 stage-1 positions (without the duplicate member's games) and stopped by the user at about 5 100 positions
  (`docs/training/data/stage1/stage1.forks.jsonl.gz`, partial, git-ignored); the rest of §5.2 (fix labels, table,
  coverage, prior fit, paired `c0` vs `c1`) are coordinator runs waiting for a go.
- **Stages 3, 4, 5: all code on main (2026-10-23, one day, eleven branches), no run yet.** `train-macro` (options,
  margin arbiter, GATE query, thinks-off `selfplay` preset, features s1 / o1, self-play runner, branch
  environment; `docs/training/MACRO.md`), `train-value` (MarginNet + numpy twin, PPO, `hold_value` /
  `line_proposal` hooks, `s3_base`, loop, rank check, death audit; `VALUE.md`), the stages 4-5 design
  `G4_STAGES45_PLAN_2026-10-23.md`, `train-genome2` + `train-mixture` (kill budget as a gene, weighted
  `mixture:<name>` opponents, pool schema 3 with history, duplicates by played games; `EXPLOITERS.md`, `MIXTURE.md`),
  `train-optype-data` + `train-optype-hooks` (the opponent-type classifier and its four consumers behind
  `optype.*` flags; `OPTYPE.md`, DESIGN §9.6), `train-league` (the stage-4 generation loop; `LEAGUE.md`),
  `train-distil` (`DISTIL.md`), `train-followups` (the `plans.suffix` reader, s2 features to the policy, the
  paired-run spec refusal). Default play byte-equal throughout: no fixture or digest moved; main gates green.
  Stage 4 step 0 done: `xs_g1_8` marked a duplicate of `br_10x` (59 / 60 identical games), mixture `lg0`.
  Measured facts that size the runs: a thinks-off self-play game costs about 47 s to round 9 on one core (the
  §5.3 loop must be sized from `tools/selfplay.py bench`, about 512 games per generation); champion games about
  35 / h on 8 workers; a paired evaluation must fit one night (120 pairs) because `evaluate(resume=)` refuses
  ablation runs; the stage-1 data has no farmer or early-rusher games, so the type classifier's first fit is at
  base rate (36 % at round 13) until the `s5` mixture games exist. Run order when the user says go: stage 2
  (labels, table, prior, paired `c1`), then stage 3 (bench, loop, rank check, three paired evaluations), then the
  league from `c1` (generation 1 from champion 0 would be inert: its counter hooks are off), then stage 5.
- **Also landed the same day (not training):** the Heli x/4 and Chinook ability ports (every loadout tower tier
  native, ABI 19; `docs/simulator/CHINOOK_ABILITY_2026-10-23.md`), the simulator UI's bot game / cursor / analysis
  table / replay viewer (`python -m bloonsim.ui --bot search --opponent br`, `--replay FILE`).

ROADMAP: D3 / D4 / D11 / D12 status lines (code done, runs pending). Next: the coordinator runs above, each an
explicit overnight job at 8 workers, and the user's game sessions (G3 screenshots, armed Training run, private match).

**2026-10-25: results and the pivot.** Stages 2, 3 and 5 ran on 2026-10-24/25 with null results: stage 2 coverage 91 %
(target 95 %), prior saves 1.4 / 3.4 % of forks (bar 30 %), `c1` pair Elo +12 [-50, +73] on 120 pairs
(`docs/training/results/stage2_counters.md`); stage 3 holdout Brier 0.29 -> 0.20 but branch ranking at chance, tau-b
-0.007 [-0.088, +0.078], its three paired evaluations stopped unfinished on the user's call (`stage3_value.md`);
stage 5 classifier `t1` farmer-vs-rusher 96 % at round 13, six-way 36 % (`stage5_optype.md`). Champion 0 unchanged;
stage 4 not run. The user then redirected the project: the defaults come from top-100 players' Battles TV matches,
not from training on the hand-built strategy (ROADMAP Decisions log 2026-10-25). Designs:
`docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md` (recorder, built, never launched) and
`docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` (pipeline, built, no ranked data yet). No further training until
the base comes from pro data.

## G5: defaults from pro play (2026-10-25)

Goal: champion-candidate defaults (per-map loadout, spot book, opening lines, opponent priors) built from pro
matches (since 2026-10-31: matches played in pro arena rooms, `dataset_tables.pro_slots`; the leaderboard rank is an
optional extra; design §8), validated on held-out matches, and adopted only through one paired evaluation. Code is on
main (ROADMAP D5, D10, E9). The recorder steps D0-S4 are replaced by the headless replay harvest
(`docs/live/BTV_HEADLESS_2026-10-29.md` §d; no clicks, the game invisible). Coordinator commands in order
(`R` = `python3 -I "<repo>/tools/venv_run.py" "<repo>"`, `DS` = `game_data/datasets/real_matches`):

1. harvest (needs the user's go to launch the game): `R -m bloonsim.btv harvest --watch-live --watch-s 28800
   --rooms pro --lists popular,trending,live/prestige --live-poll-s 120 --every-s 900 --settle-s 90
   --live-min-s 900 --live-retry-s 600,900,1200 --pace-s 25`;
2. `R tools/build_dataset.py` then `R tools/build_dataset.py --check` (ingests `<traces>/replays`, writes the pro
   tables with `--pro-rooms` = `PRO_ROOM_WORDS`);
3. `R -m bloonsim.decision.loadouts build --dataset DS --dry-run`, then without `--dry-run` (groups
   `Arena/Default,Arena/FreePowerups_BoostsOnly` pooled, no rank gate);
4. `R -m bloonsim.maps_ai.book build --pro --dataset DS --dry-run`, then without `--dry-run` (reads
   `DS/pro_tables.json`, same pooled groups; add `--score` for the scorer, engine forks);
5. `R tools/pro_holdout.py --dataset DS` (checks 1 and 3; check 1 over the pooled groups, check 3 per group);
6. `R -m bloonsim.decision.prolines build --dataset DS` (`Arena/Default`; another group needs `--out`, §8),
   then `R -m bloonsim.decision.prolines evaluate --report docs/strategy/results/pro_lines_eval.md` (every
   `plans/pro/<map>/<key>.json` on its map, `_pool/<key>.json` on `--pool-map park`; writes `meta.eval` /
   `meta.eval_config` / `meta.eval_map` per file, batches of 8 lines; a timing probe first with `--limit 4`;
   PRO_DATA_TO_DEFAULTS §3.4, 2026-10-31);
7. `R -m bloonsim.decision.bounds fit --loo --dataset DS --group <group>` (pro-room matches; `--write` only for an
   Assault / Boosts Only group);
8. write `pro.json` (`write_behaviour`), one paired evaluation `search:default,behaviour=pro,loadout=map` vs today's
   default, and champion registration (`decision/champions.json`) if it wins.

## Sequencing

| Order | Work | Who | Gate |
|---|---|---|---|
| now | G2 waves A1-A4 (`act-*`), G1 (b) C8 / C9, G1 (c) seed-flip bench | Opus agents, Fable review | per-branch unit tests; one eval after A4 |
| when recordings exist | G1 (a) economy diffs and fixes; G3 memory feed validation, latency, offline inputs, private match | user sessions + agents | trace tests; LIVE_MEMORY §7; RUNBOOK checklist |
| after G1-G3 | G4 stages 1-5 (`train-*`) | Opus agents, Fable review, coordinator runs | one evaluation per wave |

ROADMAP edits when confirmed: Phase D becomes G4 (D1 retired; D3 -> stage 4; D4 -> stage 3; D5, D9, D10 kept; D11
strategic policy and D12 decision log added); B11's logging requirement is met by G2; Phase A, C8 / C9 and Phase E are
G1 and G3 unchanged in content, re-ordered ahead of training.

## Review 2026-11-01

Superseded sequencing: see `docs/REVIEW_FRESH_2026-11-01.md` §7 and `docs/ROADMAP.md` "Review 2026-11-01". G4 retired; G3 (E4 -> E5) then
ROADMAP E10 is the order; G5's carrier changes from lines to openings and per-round profiles.
