# Training plan (2026-10-19): how learning makes the search-based bot stronger

Scope: the learning methodology only. Game-theoretic limits are in `UNBEATABLE_ANALYSIS_2026-10-19.md`, the
critical-path review in `REVIEW_PLAN_2026-10-19.md`. Written against main `e698001`; file and function names are
the ones in `bloonsim/decision/`, `bloonsim/eval/`, `bloonsim/match/pool.py`, `bloonsim/trace/dataset_tables.py`.

## Executive summary

1. The bot's strength comes from exact forks on the C++ engine; learning never replaces a verdict, it decides **what to
   fork first**, **which reaction to try first**, **which line mutation to evaluate** and **what the opponent is likely
   to do**. The engine, the kill / held / unresolved verdicts, the belief's interval invariant and the fork == live
   reaction semantics stay exact and untrained.
2. The binding constraint is forks per decision (6-9 per 0.1 s on 16 workers, 11-24 dependent forks per think). The
   first learned component is therefore a **plan-ordering surrogate** (board + plan -> lives taken / leak tick) trained
   on fork logs, whose only effect is that the first fork is usually the decisive one.
3. Fork logs are the richest free data: every fork is a labelled position, and the machine produces 5-8 M of them a day
   whether they come from decision-player games (0.04-0.07 games/s, ~1,500 forks each) or from offline batch forks on
   stored positions (60-90 forks/s). Offline exhaustive forks are the uncensored source; in-match logs are biased by
   early stops and pruning and serve as bulk.
4. Scripted-vs-scripted matches (32/s) are a **position generator**, not a decision dataset: they give diverse boards
   for the batch forker at no cost; nothing about play is learned from them.
5. Human replays (3 now, ~50-100 after the user's recordings) are the only source for the opponent model (`bounds.json`
   fit, `p_rush`, reaction delays, openings) and for the D9 test set. They are never training data for the policy
   net: too few, and the net would learn the replayed humans, not the game.
6. The league (D3) is a search problem before it is a learning problem: an exploiter is a line + bank schedule + rush
   trigger + reaction config found by search with the fork as oracle; the champion re-plans with `planner.search_lines`
   against the exploiter mixture; exploitability is the harness's best-exploiter score with a Wilson interval.
7. A policy net (D4) is justified only when measured: when the exploiter search stops finding wins while held-out
   opponents still do (coverage), or when the ordering surrogate cannot bring forks-per-verdict under the 0.1 s budget.
8. Rollout of every learned component is shadow mode first (ranks logged, no effect), then ordering, then truncation
   with a fixed coverage floor from the cheap prior so a winning rush is delayed, never excluded.
9. Two experiments start now with no recordings: the fork-log ordering surrogate (about one machine-day) and the
   exploiter search v0 against the stored park / the_rift lines (about half a day).
10. The codebase lacks a persisted fork-log format, a position dataset, a pool-level batch forker, numpy-only model
    inference with a determinism test, and a champion registry; about 2.5-3.5 k lines in total, listed in §7.

## Learnable vs exact

| Component | Learnable? | Input -> output | Plugs in at |
|---|---|---|---|
| Kill-plan ordering | yes (prior) | belief state features + plan (composition, cost fraction, spacing, boost, tags) -> expected lives taken, P(kill) | `rushes.RushPlan.prior`, `rushes.order_plans` (`Lattice.plans`), consumed by `killfinder.find_kill`'s plan order and `kill_finder_plans` truncation |
| Vulnerability-plan ordering | yes (prior) | same, opponent side -> expected lives lost | `vulnfinder.opponent_plans` -> `find_vulnerabilities` (strongest first), `EvalConfig.adversary_plans` in `planner.checkpoint_check` |
| Reaction ordering | yes (prior) | board + plan + reaction set -> P(held) | `vulnfinder.reaction_sets` (singles / pairs order), `fix_with_reactions` candidate order, `fix_candidates` in `Planner.on_unsafe` |
| Hold / kill surrogate (D1) | yes, demoted | board + plan -> lives lost, leak tick | the same ordering hooks; pruning only with an exact re-fork of the margin, never as a verdict |
| Line proposals | yes (proposal) | line + map -> which mutation, pre-screen of `LineEval.key` | `planner.mutate` (op and step choice), candidate filter before `evaluate_lines` |
| Opponent cash model params | fitted from data (user decision) | real-match `rushes` table -> `rush_income_mult`, `bank_frac`, `slack_frac`, leak table | `bounds.json` via `bounds fit --write`, `OpponentCashModel.from_priors` |
| Opponent plan prior | fitted | `OpponentPriors.p_rush(round, income, cash)`, `rush_size` -> family weights | ordering of `opponent_plans`; which checkpoint rounds `checkpoints.reserve_schedule` and `planner.CHECKPOINTS` judge first |
| Opponent reaction model | fitted | `reaction_delay` quantiles, which reactions humans use | the kill finder's defender rules (`KillFinder.run` reactions: Tower Boost timing, RHS timing, sell-and-upgrade) parameterised by delay quantile |
| Opponent type (online) | yes, small | belief history (spending, eco, farms, sends seen) -> class and conditioned priors | an input of the two priors above; no verdict reads it |
| Policy / value net (D4) | yes, later | Observation + belief -> plan scores, reaction scores, value | the three ordering hooks above, plus `fork_priority` (which think first) |
| Budgets, periods, tolerance table | calibrated by evaluation (B5), not learned online | | `SearchConfig`, `bounds.json` |
| Engine, dispatch model (`rushes.dispatch`), verdicts, escalation | **exact, never learned** | | `bloonsim/cpp`, `killfinder`, `vulnfinder`, `forkpool` |
| Belief interval, information rules (B4a) | **exact** | the true cash is inside the interval; nothing reads the match | `belief.py`, `sendinfer.py` |
| Reaction policy execution | **exact** | fork and live player run the same `ReactionPolicy.decide` | `reactions.py` |
| Action emission | **never a net** | every played action is a verified fork's plan or the line's step | `SearchPlayer._act` |

Rules: a prior may reorder and (with a coverage floor) truncate; it may not skip a think, raise a tolerance, lower a
budget or turn "unresolved" into anything. The lenient cash model already takes risk by the user's decision; it is
tuned from data and then applied exactly.

## Data yield (16 cores, machine otherwise idle; ranges are the measured ones)

| Source | Rate | Per day | What it labels | Best for |
|---|---|---|---|---|
| scripted vs scripted (`pool.run_matches`, `meta_jobs`) | 32 matches/s at round 8, ~15/s to round 30 | ~1 M matches (deterministic per seed and strategy pair: little new information after a few thousand) | boards at every round for 11 strategies x 12 maps | positions for the batch forker; smoke opponents |
| batch forks on stored positions (`forkpool`, 48-fork batches) | 60-90 forks/s | 5-8 M (position, plan, reaction set) -> verdict, lives, leak tick | uncensored labels: every plan of a position, every reaction set | plan ordering, reaction ordering, hold surrogate |
| decision-player games (`tools/evaluate.py`, `search` vs `br` / `exploiters` / `meta`) | 0.04-0.07 games/s | 3.5-6 k games; ~1,500 fork records each (censored by early stop and pruning), `rush_events`, outcomes | in-match context: which think fired, what was armed, the result | value head, league, exploitability, bulk ordering data |
| planner evaluations (`planner.evaluate_lines`) | 8-14 lines/min on 8 workers, ~20-25 on 16 | ~30 k line evaluations, each 9 checkpoints x 16 plans | `LineEval.key` per line, worst plan per checkpoint | line proposals, checkpoint surrogates |
| human replays (`tools/build_dataset.py`) | user-recorded; 3 today, ~10 per map + private Assault planned | 50-100 matches once; 500-1,500 rush events, 10-30 k decisions | real rush timing, size, reactions, openings, eco curves | opponent priors, `bounds.json`, D9 test set; never the policy net |

Highest-yield source per component: plan and reaction ordering -> batch forks on positions sampled from decision games
(diverse, uncensored); line proposals -> `search_lines` logs (accepted and rejected mutants with keys); value head ->
decision-game outcomes plus the planner's probes; every opponent parameter -> human replays only (our scripted
opponents are our own assumptions).

## 1. What is learned, what never is

The fork answers "does this plan kill / does this reaction hold" exactly; the open questions are search order and
opponent likelihood. Everything learnable above is a **prior over the search** (the ROADMAP's rule since B6 was
retired: "priors order the search; they do not license a leak"). Three consequences for the code:

* A prior is a pure function of the belief state and the candidate, with its version in every trace record, so a
  think stays identical on 0 or 16 workers (`forkpool` counts budgets on consumption; nothing changes there).
* The lattice stays complete up to `max_plans`: a prior reorders `Lattice.plans` and chooses which 256 of 960 survive,
  but the first slots of every level keep the cheap prior's round-robin over threat-tag sets (the coverage floor), so
  a camo plan against a board without camo detection is forked early whatever the model says.
* The verdict path (`find_kill`, `_find_vulnerabilities`, escalation, `robust` re-check, `verify_armed`) does not read
  the model. The subset-pruning heuristic (`kill_finder_prune`) remains the only inference without a fork, and a
  learned margin is not added to it.

What is never learned: the engine; `rushes.dispatch` (exact purchase ticks); the three verdicts and the B1 horizon;
the belief's interval and send inference; `ReactionPolicy` semantics; the leak-tolerance table and budgets at run time
(they are calibrated offline by B5 and recorded); and no network emits an action.

## 2. Data generation

**Positions.** A position is (map, side, `MatchJob` with its action stream, tick): replaying the stream on the pool to
that tick reproduces the state exactly and is cheaper than storing states (`MatchJob.actions`, `record_actions`).
Sample ticks at decision cadence from three pools: scripted-vs-scripted (cheap diversity: 11 strategies x maps x
seeds), decision-player games (the boards the bot actually reaches), and planner trajectories (lines near the
champion). Target 20-50 k positions per map, stratified by round bucket.

**Labels.** For each position, the batch forker runs the kill lattice from the attacker's real cash (plus fixed cash
levels 1,000 / 2,000 / 4,000 so late-round plans are covered) and the vulnerability lattice against the defender's
policy with the no-reaction, joint and single reaction sets. Exhaustive per position: 64 plans x (1 + up to 4 sets) =
100-300 forks, 1-4 s of machine time at 60-90 forks/s; 5 k positions a day exhaustively, or 50 k with 16 plans each.

**In-match logs** (`SearchPlayer.kill_trace`, `vuln_trace`, `rush_events`, `ThinkRecord`) come free with every
decision game and are the bulk for ordering models, with two biases to record per entry: the think stopped at the
first robust kill (later plans unlabelled) and pruned plans carry an inferred, not forked, verdict. Keep `verdict ==
"pruned"` out of the training targets.

**Volumes per day at full load:** 3.5-6 k decision games (5-9 M censored fork records, 3.5-6 k outcomes, ~50 k rush
events), or 5-8 M uncensored batch forks, or 30 k planner evaluations; the three compete for the same cores, so a
training day is split (for example 8 h batch forks, 8 h decision games, 8 h planner or league).

## 3. Opponent modelling from real matches

**From priors to plans.** `OpponentPriors` gives `p_rush(round, income, cash)` per family, `rush_size`
(cost over income and over cash), `reaction_delay` quantiles and `opening_clusters`. They enter in four places:

1. `bounds.json` (`bounds fit --write`): `rush_income_mult` = p75 of cost over income, `bank_frac` = median / 7,
   `slack_frac` from the exceedance rate (target ~10 %), the leak table from lives lost in held rushes by round bucket
   (DESIGN §9.4). This is the cash the finders and the planner judge against.
2. Plan ordering for the vulnerability finder and the checkpoint judge: weight a family's plans by `p_rush` at the
   opponent's round / income / cash estimate, so the lattice forks what humans actually send at that round first
   (the cheap prior sorts by RBE per dollar, which is what a script sends).
3. The kill finder's defender: today Tower Boost fires at first spawn and Red Hot Spikes is timed to the leak (a
   perfect human). Parameterise the reaction delay by a quantile of `reaction_delay`; "robust" = holds at the p10
   delay (fast humans), "fragile" reported with the delay at which it stops killing. Also which reactions humans use
   (`rushes.response` table: powers only, upgrades, sells) to drop reactions no human performs in time.
4. Opening book per map (`openings[map]`) for the planner's `book_slot` positions and for the belief's prior board
   when the opponent's early board is not yet seen.

**What to record first.** Parameters with their sample needs (one match gives ~25 sender-rounds per player, 5-15 rush
events, 2 openings):

| Parameter | Needs | Matches | Notes |
|---|---|---|---|
| `rush_income_mult` (p75), `bank_frac` (median) | ~40 rushes for p75 within +-0.3 | 5-8 Assault matches | must be the Assault / Boosts Only group (forced powers change rush size); Arena data does not pool |
| `slack_frac` (10 % exceedance within +-3 %) | ~100 rushes | 10-15 Assault | |
| leak table (4 round buckets, held rushes) | ~20 held rushes per bucket | 15-25 | late buckets are the scarce ones; record matches that reach round 22+ |
| `p_rush` at the finest cell (7 round x 5 income x 4 cash buckets, `min_exposure` 4) | 2,500 sender-rounds fill ~60 of 140 cells; back-off covers the rest | 50 | round bucket x income is identifiable at ~25 matches |
| `reaction_delay` | ~100 rushes with a defensive action, **and** the baseline gap per player, because today's median (297 ticks) is not distinguishable from the normal build cadence (335) | 20-30 | estimate as a hazard ratio: P(defensive action within t of first spawn) against the player's no-rush baseline |
| `openings[map]` top-3 keys | ~20-30 openings per map | 10-15 per map | park, the_rift first (stored lines exist), then hydro_dam, offside, shipwreck |

Battles TV gives Arena matches (timing, openings, reaction delays transfer); only private matches give the Assault
group, so the first 10-15 private Assault matches are the ones that unlock `bounds.json`.

**Validation of a prior** (held-out replays, leave-one-match-out): `p_rush` by log-likelihood against the
round-bucket-only back-off and a uniform baseline (it must beat both); `rush_size` and `reaction_delay` by quantile
calibration (the held-out quantiles fall inside the fitted ones' bootstrap bands); `bounds.json` by the exceedance
rate on held-out rushes (near 10 %) and by the planner's broken checkpoints before / after the refit (a refit that
makes every line feasible is suspect: check the held-out rushes it would have under-estimated). The real test is D9:
positions just before a recorded rush, replayed in spectator mode to that tick, forked with the bot's finders; the
verdict (kill / held, lives lost) against what happened. Note the sim's replay diverges from the park trace at tick
16158, so D9 positions after the first divergence need the trace's state at that tick, not a replay from the start.

## 4. League of exploiters (D3) for a search-based champion

**Champion** = (commit, `SearchConfig` preset string, `decision/plans/<map>.json` per map, `bounds.json`, model
versions). **Exploiter** = a complete opponent: a line (`lines.Line`), a bank schedule (from round r_b keep k payouts
out of eco), a rush trigger (a condition on the champion's visible board and cooldowns: Tower Boost used, a sell seen,
cash below X, a round start) and a reaction config (`ReactionConfig`: keep-last rules, RHS fraction). Today's `br`
(eco line + kill finder every 3 s) is the degenerate exploiter with no bank schedule and no trigger.

**How one is found** (search, fork as oracle): outer loop over (line mutation via `planner.mutate`, bank schedule,
trigger) with the champion as the opponent inside `planner.play_trajectory` (`EvalConfig.opponent` must accept a
decision-player spec: gap §7); inner loop: at the trigger the exploiter runs `find_kill` over its full cash with the
whole lattice (`kill_finder_plans` 960, finer `Lattice.siblings`, both spacings, boost modes) against the champion's
real board; a kill verdict ends the game. Score = win rate over 10-20 seeded games with the harness's jitter; keep the
best few per map. Exploiters found are appended to `bloonsim/eval/exploiters.json` with their champion id.

**Champion re-plan against the mixture:** `search_lines` with the adversary trajectory played against a mixture of
past exploiters (weights from their recent win rates, the harness already draws one member per game) instead of
`meta`; the hard constraint and the score are unchanged. The finders need no retraining: they are exact; what the
league improves is the line, the bounds and, through the logs, the ordering priors.

**Exploitability tracking:** per generation, `tools/evaluate.py --bot <champion> --opponent exploiters` on every
member and the new ones: best-exploiter score with its Wilson interval, the killing families and first-kill rounds
(already in the summary), on the two search maps and on three held-out maps. The criterion of D3 is that the
best-exploiter score falls over generations on the held-out maps, not on the ones it was searched on.

**Compute per generation at measured costs:** exploiter search 20 candidates x 10 games at 0.02-0.06 games/s =
1-3 h; champion re-plan ~230 evaluations of 3 trajectories against decision opponents (each trajectory 5-15
core-min instead of 10 CPU-s) = 3-5 h on 16 cores; exploitability 6 opponents x 50 games = 1-4 h. About half a
machine-day per generation, two generations a day at most; every game adds ~1,500 fork records to the D4 corpus.

**When a learned policy is needed rather than more search:** (a) the exploiter search plateaus (no new exploiter beats
the champion by more than its interval for two generations) while human replays or a held-out exploiter still find
kills: a coverage problem, which learned proposals widen; (b) the champion's forks-per-verdict do not fit the 0.1 s
cadence even with the ordering surrogate; (c) the belief is wide and the planner over-defends against it, where an
opponent-type model tightens the prior. Not needed when the exploits found are fixed by a line, a bound or a budget.

## 5. Policy-guided search (D4)

**Inputs** (from `Observation` and `OpponentBelief`, both boards; nothing the player cannot see): per tower (type,
p1 / p2, position normalised to the field, targeting, ability ready) for both boards as sets; bloons on track binned
by route fraction with RBE, camo / regrow / lead / MOAB-class flags; round, round phase, income timer; our cash,
income, lives; their lives, cash interval (lo, hi, lenient estimate), income interval; powers of both sides (uses left,
ready-in window); `own_field_sends` of the last 8 s; the sent-queue length. Map and side as embeddings.
**Candidate encoding**: composition (variant multi-hot and counts), cost as a fraction of cash, spacing, boost mode,
tags; reaction set as a multi-hot over the catalogue kinds.

**Outputs**: plan head (same weights for both roles with a role flag): expected lives taken and P(death) for a plan
on a board; reaction head: P(held) for (plan, reaction set); value head: P(win) from the position, and lives at
+60 s. Small set network per board plus an MLP, 1-5 M parameters, numpy float32 inference under 1 ms per think.

**Targets**: plan and reaction heads from fork logs (batch forks preferred; in-match logs with the censoring flags);
value head from league and evaluation game outcomes (3.5-6 k per day: this head trains last and slowest). Losses:
regression on lives, cross-entropy on death / held, with per-position ranking loss on the plan head because ranking
is what the search uses.

**How it cuts forks per verdict**: the think runs the lattice in the net's order; the first no-reaction fork is the
plan the net expects to kill (or to break us), the first reaction set tried is the one it expects to hold, and
`fork_priority` goes to the think whose value head sees more risk. The budgets and the verdict logic are untouched,
so on a position where the net is right a kill think is 2-3 forks instead of 11-16 and a threat think 3-5 instead of
16-24; where it is wrong the think degrades to today's order after the coverage floor.

**Validation**: at an equal fork budget on held-out positions (D9 human positions, league positions from unseen
exploiters and maps): recall of the exhaustive kill within 1 / 2 / 4 / 8 forks, recall of the armed hold set, the
rank of the decisive fork (median and p90), against the cheap prior and the ordering surrogate of §6 stage 0. Then
B5: Elo of guided vs unguided at the same budget on held-out maps, interval excluding zero, SPRT with 100-200 games
per arm. Determinism: identical thinks on 0 / 16 workers and across processes (float32 numpy, no wall time).

**Rollout**: shadow mode first (the net ranks, the trace records its rank of the decisive fork, no effect on play);
then ordering only; then truncation (which 256 plans the lattice keeps) with the coverage floor; `fork_priority` last.

**Failure mode to guard: the net never proposes the winning rush.** Four guards: the lattice is enumerated by
`enumerate_sends`, not by the net, so every plan still exists; the coverage floor (the cheap prior's round-robin over
tag sets fills a fixed share of each think, 25 % at first) is forked whatever the net says; the anytime search across
ticks (ROADMAP's open lever) continues down the list on later decisions, so a plan is delayed, never excluded; and an
offline audit forks a 1 % sample of live positions exhaustively and alarms when recall within the budget falls below
the shadow-mode baseline. The net decides order; the fork decides.

## 6. Curriculum and milestones

1. **Stage 0 (now, no recordings): fork-log ordering surrogate.** Train: board + plan -> lives taken (kill side),
   board + plan + set -> held (defence side), gradient-boosted trees or a small MLP on hand features (no tower
   embeddings yet). Data: 200 decision games (`search:planner` and `search` vs `br`, `exploiters`, `meta`; ~1-2 h on
   16 workers, ~300 k censored records) plus 5 k positions sampled from them forked exhaustively (~1 M forks, 3-4 h).
   Compute: one machine-day. Metric: on 500+ held-out thinks, median rank of the decisive fork <= 2 (cheap prior
   today: measure it; expected 4-8) and recall of the exhaustive kill within 8 forks >= 95 %; then forks per kill
   think and per threat think halved at unchanged verdicts in a shadow-mode match (`tools/bench_forkpool.py match`).
   Shows whether learning can bring the finders towards the 0.1 s cadence. Dependency on recordings: none.
2. **Stage 0b (now): exploiter search v0.** Opponents: `br_killfinder_deep`, a banking `br` (bank from round 10 / 12
   / 17 for 2-6 payouts), the scripted pool, against `search:planner` on park and the_rift; 50 games each (~4-6 h).
   Metric: best-exploiter score with its interval, killing families and rounds; expected to confirm or refute that
   park's two broken checkpoints (r13, r20) are exploited in play. Output: the first non-trivial `exploiters.json`
   entries and the baseline exploitability of champion 0.
3. **Stage 1 (first 10-15 private Assault matches + Battles TV per map): opponent model.** `bounds fit --write`,
   priors validated leave-one-match-out (§3), D9 test set built from positions before recorded rushes (target 100+
   positions). Metric: the finders agree with the replayed outcome on >= 90 % of reproducible positions, every
   disagreement listed with its cause; the exceedance rate of the lenient model on held-out rushes within 5-15 %.
   Then re-run `planner search` and the B5 baselines. Compute: hours. Dependency: the recordings.
4. **Stage 2 (after stage 0b and lines for all five maps): league generations 1-5.** Half a machine-day each (§4).
   Metric: best-exploiter score on held-out maps (offside, shipwreck, hydro_dam) falls by more than its interval
   over five generations; champion Elo vs the generation-0 exploiter pool rises with an interval excluding zero (100
   games per arm). Dependency: none on recordings; uses stage 1's bounds when they exist.
5. **Stage 3 (after 2-3 league generations: ~10 k games, 15 M fork records): policy net in shadow mode.** Train on
   batch forks + league logs; validate per §5 on D9 and held-out league positions; then ordering, truncation,
   `fork_priority`. Metric: at equal budget, recall within 4 forks beats the stage-0 surrogate by a margin outside
   the bootstrap interval; B5 Elo gain on held-out maps with SPRT H1 at 100-200 games per arm. Compute: training
   minutes to hours on CPU per iteration; evaluation 1-2 machine-days. Dependency: stage 2 data; D9 for validation.
6. **Stage 4 (continuous, E5 onwards): human validation.** Every private match the user plays is replayed through
   D9; the bot's live verdicts (E7 dry run) are compared with the replayed ones; priors and `bounds.json` refit
   monthly with the held-out protocol; the policy net is retrained only on sim data, re-validated on the new human
   positions. Metric: disagreement rate on new human positions stays <= the stage-1 rate.

Gate kept from the ROADMAP: everything that depends on the economy (lines, bounds, the value head) is re-run when
A2-A10 land; the fork-labelled ordering models are the least sensitive (they rank plans on the same engine) but are
retrained too.

## 7. Infrastructure gaps (rough sizes, Python lines incl. tests)

| Gap | What | Size |
|---|---|---|
| Fork-log format | `kill_trace` / `vuln_trace` are in-memory dicts capped at 4,000 (`kill_trace_max`, `vuln_trace_max`); needed: a `ForkRecord` schema (position id, role, plan key and fields, reaction set, verdict, lives, leak / death tick, ticks, escalated, pruned flag, model version, think id) written per game as JSONL by the pool worker (via `MatchOutcome.reports` or a file per job) | 300-400 |
| Position dataset | (map, side, `MatchJob` config, action stream, tick) with regeneration by replay on the pool; sampler by round bucket; the belief snapshot at that tick for the fork base (`forkpool.forker_spec` blob, 40-53 KB, optional cache) | 250-350 |
| Pool-level batch forker | `run_matches` plays matches only; needed: `run_forks(positions, lattice spec, reaction sets)` on the spawn pool with the exhaustive option, strict native, outputs `ForkRecord`s; `ForkPool` is per think and can be reused inside each worker | 300-400 |
| Training data runner | `tools/train_data.py`: N decision games with the harness's jitter and opponent mixtures, fork logs on, split by seed; a day-plan schedule (batch forks / games / planner) | 200-300 |
| Model inference in the decision layer | numpy-only float32 inference from an `.npz`, `SearchConfig.plan_prior = "cheap" / "model:<path>"`, hooks in `rushes.Lattice.plans` (prior field + coverage floor), `vulnfinder.reaction_sets`, `fix_with_reactions` order; model hash in every trace; determinism test (0 / 16 workers, two processes); the `test_no_nondeterministic_imports` rule (`planner.py` imports `random` / `time` today) extended to the model code | 300-400 |
| Training code and dependency | the repo is stdlib + numpy (Python 3.14 pinned); trees or an MLP need either a new dependency (torch / lightgbm, availability on 3.14 to check) or a numpy-only trainer (slow but enough for 1-5 M parameters on CPU); user decision (questions) | 400-800 |
| Champion registry and versioning | `champions.json`: id -> commit, preset, hashes of `plans/*.json`, `bounds.json` (add `version` / `hash` next to `fit.source`), model files; exploiters and evaluation results reference champion ids | 150-200 |
| Decision opponents in the planner | `planner.play_trajectory` / `_opponent` accept a `SearchPlayer` or `br` spec and a mixture (one member per seed); needed for exploiter search and champion re-plan | 150-250 |
| Banking best response | `br` with a bank schedule (eco until r_b, keep k payouts, full-lattice kill finder at a trigger) | 150-200 |
| League runner | generation loop: exploiter search, append to `exploiters.json`, champion re-plan, exploitability report per generation with intervals on search and held-out maps | 400-600 |
| D9 builder | positions before recorded rushes from `matches.jsonl` + `inputs/<id>.json` replayed in spectator mode to the tick (or re-synced from the trace state after the first divergence), forked with both finders, agreement report | 300-400 |
| Belief noise hook | B5's open item: a noise model on the belief for robustness training and evaluation | 100-150 |
| Anytime search across ticks | not learning, but the consumer of any ordering: verdict reuse across decision ticks within the signature skip | not sized here (ROADMAP B8 / B9 open lever) |

## Questions for the user (only those that change the plan)

1. Training dependency: may the repo take torch or lightgbm (checking availability on the pinned Python 3.14), or must
   training stay numpy-only? Numpy-only is fine for stages 0-2 and slows stage 3.
2. Machine time: can the 16 cores run overnight data generation and league generations unattended (8-16 h blocks)?
   The volumes in §2 and the half-day-per-generation estimate assume it.
3. Recordings: how many private Assault / Boosts Only matches can be recorded in the first batch? Fewer than 10 leaves
   `bounds.json` on defaults and moves stage 1 behind stage 2. Preferred map order: park, the_rift, hydro_dam, then
   offside, shipwreck.
4. One model for all maps (held-out-map generalisation is then the metric) or per-map models and lines allowed (more
   data per map needed, no held-out-map test)? The plan assumes one model, per-map lines.
5. Exploiter loadouts: meta loadout only, or any loadout? Any loadout brings C8's non-native towers (Cobra, Heli x/4,
   Engineer 4/x) into the league and needs engine work first.
