# The ordering surrogate: a learned fork order (branch `train-prior`)

G4 plan `docs/training/G4_PLAN_2026-10-21.md` §3.5 (contract), §5.2 step 3 (the coordinator's fit and check),
§6 (play changes). Uses the numpy nets of `train-infer` (`docs/training/INFERENCE.md`).

**What it is.** A finder (kill gate, kill / curve think, threat think, the anytime loop) forks the plans of a
lattice in order until its fork budget runs out or it finds what it looks for. The cheap order
(`rushes.order_plans`) ranks by level, then round-robin over threat tag sets, then the formula prior. The learned
prior is a small MLP that scores each plan of the **already cut** list (`max_plans`) from the plan's features and
the defender's board, and reorders the list **below a coverage floor**. The plan set never changes and no verdict
changes: every plan is forked the same way, only earlier or later. What can change is which plan is the first
robust kill and which plans fit the budget.

**Default play is byte-equal**: `plan_prior.mode` is absent from `default.json` (read with `.get`, absent =
`formula`), so the default `PlanPrior` is main's (same fields, repr, hash; `test_forkprior.py` pins it) and every
digest and fixture is unchanged.

## Files

| File | What |
|---|---|
| `bloonsim/decision/forkprior.py` | `context_features`, `plan_rows`, `feature_matrix`, `score_plans`, `floor_slots`, `learned_order`, `apply_prior` |
| `bloonsim/decision/behaviour.py` | `PlanPrior` gains `mode`, `floor`, `ctx`, `net`, `bind(ctx)`; `CheapPrior.__init__` reads `plan_prior.mode` / `plan_prior.floor` |
| `bloonsim/decision/rushes.py` | `Lattice.plans`: after the cheap order and the cut, `forkprior.apply_prior` for a bound learned / shadow prior |
| `bloonsim/decision/queries.py` | `_run_lattice`: binds a learned / shadow prior to the defender's context before the lattice is built |
| `bloonsim/train/prior.py` | rows and labels from fork records, the replay featurizer, the torch fit and export, `evaluate` |
| `tools/train_prior.py` | `fit`, `eval`, `export` |
| `tests/decision/test_forkprior.py`, `tests/train/test_prior.py` | the tests below |

## Modes and the floor (behaviour params)

| Param | Values | Meaning |
|---|---|---|
| `plan_prior.mode` | `formula` (absent) | main's cheap order; `fns["plan_prior"]`, when present, is the old 8-feature linear / net score inside the formula's slot |
| | `learned` | the cheap order cut to `max_plans`, then reordered by the net under the floor; `RushPlan.prior` = the learned score |
| | `shadow` | the cheap order kept; `RushPlan.prior` = the learned score (logging, for a calibration run) |
| `plan_prior.floor` | `tags` (default) | the first plan of every threat tag set at level 0 in the cheap order keeps its slot |
| | `<k>` | the cheap order's first `k` keep their slots |

A `learned` / `shadow` behaviour needs `fns["plan_prior"]` with 32 inputs (refused on load otherwise); in those
modes `PlanPrior.fn` is None (the net lives in `PlanPrior.net`), so the cheap order is the formula's and the native
lattice build (`live-cpp-lattice`) still runs; the learned post-processing is Python, in `Lattice.plans`.

**Binding.** Only lattices built through the `LATTICE` query are bound (`queries._run_lattice`): the kill gate,
kill / curve thinks, the threat think's opponent plans, the anytime loop. Defender = the opponent for our kill
lattice (`sender` attacks `1 - sender`), `me` for the threat lattice (`opponent=True`). `ctx` is part of the prior's
equality and hash, so the lattice memo and the cross-decision plan cache key on it; the memo and the cache hold the
final (reordered) list. An unbound prior (`ctx` None: the batch forker, the planner's checkpoint judge, the player's
direct `lattice_for_state` calls) behaves as `formula`. The minimal / cheap plans `opponent_plans` inserts after the
first third keep their place.

**Ties and batching.** All plans of one lattice are scored in one `fn.score` call (a row's result can differ by 1
ULP between batch shapes, INFERENCE.md); ties go to the cheap rank.

## Features (32 floats: `plan_v1` + `ctx_v1`)

`plan_v1` = `behaviour.plan_features` (8): RBE per $, RBE-weighted speed, sqrt(RBE), boosted, cost / 1000, sends,
camo share, regrow share.

`ctx_v1` = `forkprior.context_features(state, defender, gd)` (24, `CONTEXT_NAMES`), all of the defender:

| # | Name | Value |
|---|---|---|
| 0 | `round` | the defender's field round / 30 |
| 1 | `lives` | lives / 150 |
| 2 | `cash` | cash / 5000 (in play the belief state's: the opponent's cash is the belief's estimate) |
| 3, 4 | `tb_uses_left`, `tb_ready` | Tower Boost: uses left (max 3) / 3, ready now (`match.powers.is_ready`) |
| 5, 6 | `rhs_uses_left`, `rhs_ready` | Red Hot Spikes: the same |
| 7-20 | `<type>.count`, `<type>.max_tier` | per type of the frozen list Bloonchipper, MonkeyApprentice, DartlingGun, TackTower, NinjaMonkey, BombTower, MonkeyVillage: count / 4, max over its towers of max(p1, p2) / 4 |
| 21, 22 | `other.count`, `other.max_tier` | every other non-farm tower (kind `tower`) |
| 23 | `farms` | Banana Farm count / 4 |

The type list is a literal tuple (a feature layout must not grow with `bridge.NATIVE_TOWER_TYPES`).

## Training data and labels (`bloonsim/train/prior.py`)

Rows: one per (lattice question, plan) of a `ForkRecord` JSONL, grouped by `ids.query_id`, sorted by
`order.prior_rank` (the cheap rank the labels were made with: label with the default behaviour). Batch labels
(`tools/batch_forks.py label --exhaustive`: every plan of the cut list forked) are the intended source; in-match logs
work too, with every plan that has a `pruned` record dropped. The no-rush baseline record is not a row.

* **kill** lattices: label 1 = robust kill = the no-reaction fork and every `joint` (robustness) set fork of the
  plan say `kill` (in-match logs, no set names: every record of the plan); a capped kill (`unresolved`) is not one.
* **threat** lattices: label 1 = not held under the joint set (the `joint` record, else `none`, else the plan's last
  record has a verdict other than `held`).

Features are recomputed from the replayed position (`ReplayFeaturizer`: `positions.replay_positions`, the sender's
catalogue for the plan features, the defender's board for the context). The positions file defaults to the label
file's sibling `X.positions.jsonl` (§5.2's names). Split by match: sha256 of the match id, the first 8 hex digits as
a fraction below `--holdout-frac` (0.5) = holdout.

**Model.** `Linear(32, 64) ReLU Linear(64, 64) ReLU Linear(64, 1) Sigmoid`, trained on standardised inputs; the
mean / std are folded into the first layer at export (the exported net takes raw features). Loss = BCE +
`rank_weight` (1.0) x pairwise logistic ranking loss over (decisive, not decisive) plan pairs of one query (at most
256 per query, first in row order). Full-batch Adam, lr 3e-3, 300 epochs. `torchio.set_determinism(seed,
threads)`; `--threads 1`: two fits export identical bytes (tested). Export: hook `plan_prior`, kind `score`,
features `plan_v1+ctx_v1`, `trained` = seed, epochs, rows, queries, pairs, data digest, last loss.

## Commands (coordinator, §5.2 step 3)

```
python3 -I tools/venv_run.py . tools/train_prior.py fit --forks docs/training/data/stage1/stage1.forks.jsonl.gz \
    --split train --out docs/training/runs/stage2/prior_p1.npz --seed 1 --threads 1
python3 -I tools/venv_run.py . tools/train_prior.py eval --forks docs/training/data/stage1/stage1.forks.jsonl.gz \
    --split holdout --npz docs/training/runs/stage2/prior_p1.npz [--json docs/training/results/stage2_prior.json]
python3 -I tools/venv_run.py . tools/train_prior.py export --npz docs/training/runs/stage2/prior_p1.npz --name p1
python3 -I tools/venv_run.py . tools/replay_decisions.py --compare-behaviours default p1 \
    --positions b3:base,b3:rhs,b3:farms,spend:fixhold,spend:dropped
```

`eval` prints per role (kill / threat lattices): queries, queries with a decisive plan, the decisive fork's rank
(1 = forked first) under the cheap and the learned order (median, p90, mean), the share of decisive plans within the
first 1 / 2 / 4 / 8 forks of each order (for kill lattices: the recall of the exhaustive robust kill), the forks
spent up to the decisive fork (each plan counts its records in the labels) and the saving. `--floor` evaluates
another floor. §5.2's 30 % rule reads `fork_saving`.

Resuming an interrupted label run: `tools/batch_forks.py label ... --out <f>.forks.jsonl.gz --resume` keeps the
existing file instead of overwriting it. It reads the rows already there (through a gzip stream a killed writer cut
off), keeps every position whose rows are complete (keyed by each row's `ids.position_id`; a position's rows are
contiguous, so all but the last position in the file are complete and the last one is labelled again), rewrites the
file to its first header plus those rows, labels the remaining positions and appends them as a new gzip member, which
`declog.iter_log` (and so `train_prior.py`) reads transparently. The `--summary` JSON gains a `file` block that counts
the rows and positions of the whole final file (`stats` stays the new run's). Use the same `--positions`, `--n` and
spec flags as the first run. Without `--resume` the behaviour is unchanged (`tests/train/test_label_resume.py`).

## Checks (tests)

* `tests/decision/test_forkprior.py`: the default prior is main's (fields, repr, behaviour hash); the behaviour
  reads mode / floor and refuses a learned mode without a 32-input net, an unknown mode, a bad floor; `bind` keys the
  hash on the context; `context_features` by hand on B3 `base`; `learned_order` (floor `tags` / `k`, ties); a
  planted `learned` prior (one dense layer that roughly reverses the cheap order) on the B3 boards and Park r22,
  kill and threat lattices: the plan set equals the cheap one, the floor plans keep their slots, the order below
  moves, `RushPlan.prior` = the one-call batched score, `shadow` keeps the order, every other plan field is the
  cheap plan's; an unbound learned prior is pickle-equal to the formula's lattice; the native build runs with a
  bound learned prior (0 fallbacks); KILL (12 forks) and THREAT (10 forks) queries at both orders on the four
  boards: every (plan, reaction set, offset) both forked has the same verdict; the planted order and its fork
  records equal on 0 and 8 fork workers and in a second process; (slow) `compare_behaviours default <planted>` on
  `b3:base,b3:rhs,b3:farms`: 0 verdict diffs.
* `tests/train/test_prior.py`: labels / ranks / fork counts on a planted record file; `evaluate` hand-computed;
  fit determinism (bytes), numpy == torch within 1e-5 on the exported net, the CLI export loads as a learned
  behaviour; the split; end to end on one short real position (park, round 7): the batch labels, the replay
  featurizer's rows equal the replayed lattice's features, the CLI `fit` twice gives equal bytes, `eval` prints.

## Not done here / open for the stage run

* `ForkRecord.order.model_hash` stays None: the records are built by `queries._records` (outside this branch's
  functions); the behaviour hash in every record's `versions` identifies the weights, and `prior_score` carries
  the learned score.
* The context in the labels comes from the true state, in play from the belief state (the opponent's cash differs);
  the stage-2 evaluation measures the effect.
* No fit on real data on this branch (§5.2 is the coordinator's run).
