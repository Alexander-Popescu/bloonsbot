# Strategic value and margin policy: trainer, hooks, loop (branch `train-value`)

G4 plan §3.8 (contracts §4.2-4.5). Default play is byte-equal: `default.json` is untouched (hash `d67d84f9...5989`),
its `arbiter.kind` is `priority`, and a margin behaviour without the `hold_value` bundle still plays `PriorityPolicy`.
Built on `train-macro` (`docs/training/MACRO.md`) and `train-infer` (`docs/training/INFERENCE.md`).

## What is where

| Piece | File | Notes |
|---|---|---|
| `MarginNet` (torch), export / import of the bundle | `bloonsim/train/model.py` | `state` F->256->128, `option` G->64, `joint` 192->64->1, `v_win` 128->64->1 sigmoid, `v_lives` 128->64->1; the two embeddings are ReLU'd by the composer; 116 547 parameters at F = 206, G = 24 |
| Targets: GAE, lives60, the refused-option mask, the dataset | `bloonsim/train/data.py` | `load_dataset(dirs, policy_hash=, maps=, features=, base_rates=)`; `Dataset.digest()` |
| PPO update, Brier | `bloonsim/train/ppo.py` | `PPOCfg`, `fit(ds, cfg, net=)`, `brier(policy, ds)` |
| `NetPolicy`, `CheapPrior.margin_policy()` | `bloonsim/decision/behaviour.py` | numpy float32, all K options in one batch call |
| `line_proposal` | `bloonsim/decision/planner.py` | `search_lines(behaviour=)`, `line_ops`, CLI `search --behaviour` |
| The stage-3 base behaviour | `bloonsim/decision/behaviours/s3_base.json` | default + `arbiter.kind = margin`, `arbiter.margin_mode = act`, no weights |
| The loop | `bloonsim/train/loop.py` | `LoopCfg`, `loop`, `train_generation`, `quick_generation`, `digests` |
| Rank check | `bloonsim/train/econ.py` | planted economy set, branch ranking, Kendall tau-b + bootstrap |
| CLI | `tools/train_value.py loop / train / quick / export / rank-check`, `tools/death_audit.py` | wall clock only here |

## The model and the policy

`NetPolicy.score(x, ox, mask)`: `h = relu(state(x))`, `e_k = relu(option(ox_k))`, `logit_k = joint([h || e_k])`,
`-inf` off the mask; value `(v_win(h), v_lives(h))` = (P(win), lives lost in the next 60 s / 150). The bundle's
`__spec__.features` must be `s1/o1` and its input sizes F / G of `features.py` (refused otherwise). numpy == torch
within 1e-5 (tested). Inference: about 40 us per boundary (measured on the synthetic set).

**`s2`** (train-followups). A behaviour with `optype.enabled` and `optype.features` gets `NetPolicy(fn, s2=True)`:
the bundle must say `s2/o1` with a state input of F2 = 214, and `MarginArbiter` feeds `state_features_s2` (the
player's type posterior appended). Either side without the other is refused: an `s1/o1` bundle on an
`optype.features` behaviour, or an `s2/o1` bundle without the flag, raises at the first `margin_policy()`. The
self-play shard's meta then says `features: "s2"`, `F: 214`. `load_dataset(..., features="s2", base_rates=...)`
reads `s2` shards as they are and upgrades `s1` shards (`meta.features` `s1` or absent) with `features.upgrade_s1`.
`base_rates` is six floats in `optype.TYPES` order, or a mapping by map with an optional `"all"`; it is required
for an upgrade, and `p_rush3` / `cost_over_income` (default 0) fill the tail. `Dataset.upgraded` counts the
upgraded shards. An `s2` shard loaded for an `s1` model is refused. `loop.py` / `train_value.py` / `model.py` still
build and train `s1` (F) only. Retraining on `s2` needs three changes: `margin_net(F2, G)`, `model.FEATURES` /
the export on `"s2/o1"`, and `load_dataset(features="s2")` in `loop.py`. Those files belong to train-value and are not wired in this branch.

`CheapPrior.margin_policy()`: `NetPolicy` when `fns["hold_value"]` is a `margin_v1` bundle, `PriorityPolicy` without
weights; a `hold_value` weight of another kind (a linear `hold_value.w`) raises. One object per behaviour (cached).
`MarginArbiter.get_policy` (train-macro) calls it; `set_policy` (self-play's `SampledPolicy`) still wins.

## Targets and the update

* Rows: the learner sides' boundaries with >= 2 valid options (the arbiter's sink), from shards whose
  `meta.policy.hash` is the generation's policy (`selfplay.margin_behaviour(policy).hash`); `past:` opponents write no
  shard; the option a gate refused at a boundary is masked out of that row.
* Reward `z` in {+1, 0, -1} (the harness's lives adjudication at the limit) on the last row, gamma 1; GAE(0.95) on
  `2 p_win - 1` of the model before the update; advantages normalised over the set.
* Win head: BCE on `(z + 1) / 2`; lives head: MSE on `(lives_me[t] - lives_me[j]) / 150`, `j` the first boundary
  with `tick >= tick[t] + 3600` (else the side's `lives_end`), clipped at 0.
* PPO ratio against the sampler's mixture `(1 - eps) softmax(logits / T) + eps / n_valid` (each shard's T / eps), so
  the ratio is 1 when the weights are the behaviour's. Loss = clip 0.2 + 0.5 BCE + 0.1 MSE - 0.01 entropy; Adam 3e-4,
  3 epochs, minibatch 4 096, grad-norm 1.0. A fresh net first fits its value heads alone for one epoch
  (`value_warmup`), so generation 0's advantages do not come from an untrained win head.
* Determinism: `set_determinism(seed, threads)`, a seeded `torch.Generator` for the minibatch order; two fits with
  threads 1 export identical npz bytes (tested).
* Cost (measured, threads 1): about 2 ms per step on 96 rows, about 37 ms per 4 096-row step; a 3 000-game
  generation (~750 k boundaries) is ~550 steps, ~20 s. Training is negligible next to self-play.

## The loop

`tools/train_value.py loop --run DIR ...` (module docstring of `bloonsim/train/loop.py`): per generation g:
self-play of policy g-1 (g = 0: `s3_base`) in resumable batches (`DIR/g<g>/batches/b<k>.json`), PPO (g = 0 fresh,
later warm-started from g-1's exported weights), `DIR/g<g>/model.pt` + `train.json`, the behaviour
`DIR/behaviours/s3_<run>_g<g>.json/.npz`, then `quick` (greedy games of g vs g-1 on the training maps: g's mean
score) and the held-out Brier (greedy games of g vs g-1 on the holdout maps, never trained on: the win head's Brier
on their boundaries); `DIR/loop.json` row per generation. A generation with a row is skipped by `--resume`; a
resumed run with a different config is refused. `past:<w>` (no name) is expanded to the base and every generation
before g-1, weight split evenly. Seeds: `SeedSequence([seed, g, stage])`.

`export --run DIR --name <run> --generation g [--out-name N]` copies a generation into `decision/behaviours/` for the
evaluation (`--ablate "behaviour=N"`). See "Open" for the `test_behaviour.py` line this needs.

## Rank check

`bloonsim/train/econ.py` (module docstring). (a) Planted economy set: park scenario boards at rounds 13 / 18 / 22, two
cash levels each, the exact kill curve by `find_kill` at C + n x income, n = 0..2 (12 forks, 6 plans per level):

| board | kill curve |
|---|---|
| r13 $150 + 250 / payout | none |
| r13 $6 000 + 400 | none (the reacting defender saves every plan of the cut lattice) |
| r18 $300 + 350 | robust kill after 1 payout |
| r18 $12 000 + 600 | fragile only |
| r22 $400 + 900 | none |
| r22 $4 000 + 900 | robust kill now |

`save` must rank above every `eco:*` exactly when the curve kills: the planted linear policy passes 6/6, its
negation 0/6, `PriorityPolicy` 2/6 (it always ranks an offered `save` first: right on the two kill boards, wrong on
the four holds; in play `save` is only offered while the curve's hold exists, so the set tests a learned policy
that sees a `save` row it should not take). Build cost < 1 s (112 forks in all).
(b) Held-out positions (`--positions`: a `positions.write_positions` file with its streams): probe the first margin
boundary (selfplay players, priority policy), force every valid option (`MacroEnv._run`), 4 seeds x 120 s, target
= deaths first, then our eco value minus theirs; Kendall tau-b of the policy's logits and of the priority ranking
(`line_eco` first, the rest tied) per position, mean with a bootstrap 95 % interval. Measured cost: one position
with 7 valid options, 2 seeds x 15 s: 9.4 s inline; at 4 seeds x 120 s expect about 5 min per position on one
core (7 options x 4 seeds x ~11 s).

## Death audit

`tools/death_audit.py --eval <evaluate --json> --logs <log dir>`: per arm (base, each ablation variant) the bot's
deaths by round and in rounds 19-23, and every death after a `held` verdict on the killing family (`br.killed_by`,
else the last rush event's waves) in the latest think that forked that family (exact family string, else its
bloon-set part): the held-deaths. Planted test in `tests/train/test_value.py`.

## Departures from §3.8 (and why)

1. `MarginNet` is ~117 k parameters, not ~80 k: the shapes are the plan's, F is 206 (the plan expected 170-200).
2. The embeddings' ReLU is applied by the composer (`NetPolicy`, `MarginNet.forward`), not stored in the nets: the
   npz format allows no output activation other than sigmoid / tanh (`torchio.mlp_layout`).
3. `margin_policy()` without weights returns `PriorityPolicy()` (no parameters): the `hold_value.*` rung numbers
   already order exactly as it does (save, then the rest); reading them would change nothing.
4. PPO extras the plan does not name: the ratio uses the sampler's T / eps mixture (else generation 0's ratios are
   off by the epsilon share), advantages are normalised, a fresh net gets one value-only warm-up epoch.
5. `quick` and the holdout Brier play greedy games of g against g-1 (`past:`), sized by `--quick-games` (default 16)
   and `--holdout-games` (default 8) instead of the plan's 200: at the measured 47 s per game to round 9 (MACRO.md),
   200 games are ~10 min per generation on 16 workers; the coordinator sets the size.
6. The behaviours of a run are written to `DIR/behaviours/`, not `decision/behaviours/` (`export` copies one): a
   `margin_v1` bundle in `decision/behaviours/` breaks `test_behaviour.py`'s `fn.w.dtype` line (see Open).
7. The `line_proposal` byte-equality test runs a 2 x 1 real search (`kinds=("eco",)`, `max_round` 8, `checkpoints=()`)
   plus the full 2 x 4 mutation sequence with a fake evaluation; the plan's planted 2-generation search with the
   checkpoint vulnerability forks would be minutes.
8. The integration test runs at 2 games x 2 generations to round 4 with a thinner preset (`selfplay` with kill
   period 60 s, 2 kill forks, 4 vuln forks, 2 gate forks) plus 1 quick and 1 holdout game per generation; the
   plan's 4 games to round 6 with the `selfplay` preset on 1 worker is `test_loop_spec_size_twice_equal` (slow).
9. `digests()` leaves out the holdout / quick shards' digest: their meta names the `past:` opponent by path (the
   run directory); the rows, Brier and score are compared. The same holds for self-play shards of generations that
   draw `past:` opponents: two runs compare equal only in the same directory then.
10. The planted economy set's high-cash boards do not all kill (r13, r18): the curve is exact (the defender reacts),
    so the set has two kills and four holds rather than one of each per round.
11. `rank-check --workers` parallelises positions with a spawn process pool in the tool (`econ.branch_job`).

## Measured (unit tests, not an evaluation)

* One PPO step: ~2 ms on 96 synthetic rows, ~37 ms on a 4 096-row minibatch (threads 1). One epoch on the 96-row
  synthetic set lowers the loss 0.3388 -> 0.3330.
* `NetPolicy.score`: ~40 us per boundary (K = 10, one batch call).
* The loop integration test (2 generations x (2 self-play + 1 quick + 1 holdout) games to round 4, thinner preset,
  inline): ~100 s per run, of which training is < 1 s; i.e. `quick` and the Brier cost exactly their games.
* The planted economy set: < 1 s, 112 forks. One branch-ranking position (7 options, 1 seed x 10 s): ~9 s.

## Commands for §5.3 (recommended sizes at the measured game cost)

Self-play costs ~47 s per game to round 9 inline (MACRO.md) and more per game to round 40; on 16 workers expect a few
hundred games per hour. Size the loop from step 1's games/s: `--games` = games/s x 7 200 (two hours of self-play per
generation), `--quick-games` 32, `--holdout-games` 16 (~10 minutes per generation).

```
# 1. bench (minutes) and the worker-count check
python3 -I tools/venv_run.py . tools/selfplay.py bench --games 32 --workers 16 --policy s3_base --maps park,the_rift \
    --opponents self:1.0 --json docs/training/runs/s3_bench/bench.json --out docs/training/runs/s3_bench
python3 -I tools/venv_run.py . tools/selfplay.py replay --check 4 --workers 4 --rounds 10 --policy s3_base \
    --out docs/training/runs/s3_check
# 2. the loop (data run, resumable: re-run with --resume after an interruption)
python3 -I tools/venv_run.py . tools/train_value.py loop --run docs/training/runs/s3a --generations 4 --games 512 \
    --batch 64 --quick-games 32 --holdout-games 16 --maps park,the_rift --holdout-maps offside,shipwreck,hydro_dam \
    --opponents "self:0.5,past:0.2,exploiters:@stage1:0.15,meta:0.15" --workers 16 --seed 1
# 3. rank check: the planted set and 64 held-out positions (4 seeds x 120 s: ~5 min per position per core, ~20 min)
python3 -I tools/venv_run.py . tools/train_value.py rank-check --behaviour docs/training/runs/s3a/behaviours/s3_s3a_g<best>.json \
    --planted --positions docs/training/data/stage1/stage1 --maps offside,shipwreck,hydro_dam --max-positions 64 \
    --workers 16 --out docs/training/results/stage3_rank.md
# 4. export the candidate (after the test_behaviour.py line below), then the plan's paired evaluations + the audit
python3 -I tools/venv_run.py . tools/train_value.py export --run docs/training/runs/s3a --generation <best>
python3 -I tools/venv_run.py . tools/evaluate.py --bot search:planner --opponent br --maps offside,shipwreck,hydro_dam \
    --ablate "behaviour=s3_s3a_g<best>" --max-games 198 --batch 30 --workers 16 --seed 31 \
    --log-dir docs/training/runs/s3a/eval_br --json docs/training/runs/s3a/eval_br.json --md docs/training/results/stage3_eval_br.md
python3 -I tools/venv_run.py . tools/death_audit.py --eval docs/training/runs/s3a/eval_br.json \
    --logs docs/training/runs/s3a/eval_br --out docs/training/results/stage3_death_audit.md
```

`--generations` can be raised later with `--resume` (the config check ignores `generations` and `workers`).

## Open for the stage-3 run

* `tests/decision/test_behaviour.py` reads `fn.w.dtype` for every behaviour in `decision/behaviours/`: a `NetBundle`
  has no `.w`. Before `export` puts an `s3_*` behaviour there, that line needs to accept nets (one-line change, not
  this branch's file): e.g. `ws = [fn.w] if hasattr(fn, "w") else [l.w for n in (fn.nets.values() if hasattr(fn,
  "nets") else [fn.net]) for l in n.layers]` and assert each is float32.
* The held-out position set for `rank-check --positions` (§5.3 step 3's `econ_holdout`) does not exist yet: it is
  `positions.sample_positions` over streams of held-out games with `record_actions` on (stage-1
  `tools/exploitability.py --streams-out` on offside / shipwreck / hydro_dam, or a self-play run with
  `SelfPlayCfg.record_actions`).
* Self-play throughput dominates everything (§5.3 step 1 measures it); the trainer, the export and the inference are
  negligible.
