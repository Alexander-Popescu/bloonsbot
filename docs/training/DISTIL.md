# The distilled champion (branch `train-distil`)

G4 plan §3.9 (contracts §4.2-4.5, §5.4), stages 4-5 plan §3.6 (the RL oracle plays against it) and §5.0 run S3-5.
A fast copy of a champion: the `selfplay` preset (thin thinks) plus a behaviour-cloned `hold_value` bundle trained to
reproduce the champion's **boundary choices** and its **exact-rung outcomes** (fix bought, kill order started: two
extra binary heads on the `MarginNet` trunk). Default play is byte-equal: nothing in `bloonsim/decision/`,
`bloonsim/eval/` or the champion's files reads the new module; `model.py` is unchanged (the heads live in
`distil.py`).

## What is where

| Piece | File | Notes |
|---|---|---|
| Data run (shadow champion games), per-game resume | `bloonsim/train/distil.py` (`DataCfg`, `data_jobs`, `run_data`, `player`, `DecisionOnlySink`) | `selfplay.build_jobs` of the greedy champion; every learner side rebuilt by `distil:player` |
| Labels, alignment | `distil.py` (`exact_events`, `align`, `MisalignedLog`) | from `DecisionRecord.choices` / `margin` |
| Dataset, by-game split | `distil.py` (`load_distil`, `DistilSet.split`, `split_games`) | value targets from `train.data` |
| Model, trainer | `distil.py` (`distil_net`, `DistilCfg`, `fit`) | `MarginNet` + `fix_now` / `kill_now` heads |
| Export, heads sidecar | `distil.py` (`export`, `export_arrays`, `load_heads`) | `margin_v1` behaviour + `margin_v1d` sidecar |
| Agreement, bench jobs | `distil.py` (`agreement`, `agree_on`, `predict`, `bench_jobs`, `distilled_spec`) | |
| CLI | `tools/train_distil.py data | fit | agree` | wall clock only here |
| Tests | `tests/train/test_distil.py` | 18 tests, ~50 s |

## Data

`tools/train_distil.py data --champion <behaviour> --preset <the champion's preset> --mode shadow ...` =
`selfplay.build_jobs` with the champion as the policy, temperature 0 and epsilon 0 (greedy), and every learner side
built by `distil.player`: `Decider.from_preset(preset, behaviour=shadow_behaviour(champion, mode))` with
`arbiter.kind = margin` and `arbiter.margin_mode = mode`, its own margin policy (`hooks.margin_policy()`: `NetPolicy`
for a learned champion, `PriorityPolicy` for champion 0), a `TrajectoryWriter` as `margin_sink` (the shard,
`<out>/shards/g<i>_s<side>.npz`) and a decision log without fork records (`<out>/logs/g<i>_s<side>.decisions.jsonl.gz`;
the fork records are most of a champion log's bytes and the labels never read them). `self` games give two shards
(both sides champions); `exploiters:` / `meta` opponents one; `past:` opponents play as in self-play, no shard.

* `shadow` (the plan's mode): the arbiter enumerates, masks, scores, gates and logs the options, and emits the
  priority path. For champion 0 that is exactly its play. For a learned champion (`arbiter.margin_mode = act` in
  its file) shadow overrides it: the game follows the priority path at the margin, the labels are the champion
  net's choices on those states. `--mode act` keeps the champion's own margin play (on-policy states); see "Open".
* **Per-game resume**: the jobs are a pure function of the config (game `i` from `SeedSequence([seed, i])`, the
  self-play rule). A game is done when all its shards and logs exist (the recorder closes the log before it writes
  the shard: a shard implies a complete log); `--resume` plays the others only. `<out>/data.json` keeps the config
  (a resume with another config except `games` / `commit` is refused) and one row per invocation (played, skipped,
  boundaries, forks by kind, outcomes by opponent); `<out>/wall.json` the wall times. Raising `--games` with
  `--resume` adds games. The loop's batch resume (`loop.play_batches`, a JSON row per batch) does not fit: it
  builds `selfplay.player` jobs (act mode, no decision log) and loses a whole batch on interruption.

## Labels

Boundaries = the decision records with a `margin` group (every boundary, also those with one valid option); the
shard's rows = the boundaries with >= 2 valid options. **Alignment** (refused with `MisalignedLog` otherwise): the
log exists; its header's side is the shard's; the margin ticks with >= 2 valid options equal the shard's `tick`
array exactly; per row the record's option mask equals the shard's `mask` and `options[choice].key` equals the
record's `choice`.

The exact-rung labels of the row at tick `t` cover its **segment** `[t, next boundary)`. An exact rung never fires
on a boundary decision (`Exact.at_margin`): it pre-empts the running option and the next margin decision is a new
boundary, so "now" for a boundary is "before the next boundary".

* `fix_now`: a decision of the segment has `choices.emitted[].kind == "fix"` (a purchase of the fix need; an
  emitted row exists only when match actions were issued, so a hold is not a purchase).
* `kill_now`: a decision of the segment has `choices.emitted[].kind == "send_plan"` with a `(key, gate.query_id)`
  not emitted earlier in the game: the first send of a kill order (also a counter-rush or a pending kill: the
  same action kind). The `DecisionRecord` holds no "order created" flag; the first emitted send is derived from
  `choices` as above (no declog change needed).

Events before the first boundary and events in a segment whose boundary has one valid option are counted
(`DistilSet.labels`: `events_before_first_boundary`, `events_in_single_option_segments`), not assigned.

The value targets are `train.data`'s: `win = (z + 1) / 2`, `lives60_targets`; the mask is `effective_mask` (a
gate-refused option off). The split is by match (`game_id`, both sides of a `self` game together):
`Generator(PCG64(SeedSequence([seed, 0x6469]))).permutation` of the sorted ids, the first `ceil(frac x n)` held out.

## Model, trainer, export

`DistilNet` = `train.model.MarginNet` (unchanged; its export is byte-equal) + `fix_now` and `kill_now` =
Linear(128, 64) ReLU Linear(64, 1) Sigmoid on `relu(state(x))`. Loss = masked cross-entropy on the champion's choice
+ `c_heads` (1.0) x (BCE fix + BCE kill, `pos_weight` 1.0) + `c_win` (0.25) x BCE(win) + `c_lives` (0.1) x
MSE(lives60); Adam 1e-3, 8 epochs, minibatch 1 024, grad-norm 1.0. `set_determinism(seed, threads)` and a seeded
`torch.Generator` for the minibatch order: two fits with threads 1 export identical bytes (tested). `--init-from-
champion` starts the trunk from the champion's own `margin_v1` bundle (`model.net_from_arrays`).

**Export** (`fit` writes both):

* `<out-dir>/<name>.json` + `.npz`: `train.behaviours.write_behaviour(name, base=<champion>, overrides={
  "arbiter.kind": "margin", "arbiter.margin_mode": "act"}, arrays=<hold_value>)`, the bundle of kind **`margin_v1`**
  (the five nets). `load_behaviour` loads it and `hooks.margin_policy()` returns `NetPolicy` (tested). Every other
  parameter and hook weight is the champion's.
* `<out-dir>/<name>.distil.npz`: the same `hold_value` arrays plus `fix_now` / `kill_now`, kind **`margin_v1d`**
  (`load_heads`: `nets.net_fns_from_arrays` builds a `NetBundle`; `NetPolicy(bundle)` scores it identically, it
  reads the five nets only; `trained.policy_model_hash` names the playing bundle's model hash).

Why two files: `nets._check_margin_v1` refuses any net beyond the five, and `CheapPrior.margin_policy()` refuses any
kind but `margin_v1`; both are `bloonsim/decision/` (not this branch's). The heads are therefore not read in play.
The one-line change that would put them in the behaviour file: in `decision/nets.py` `_check_margin_v1`, check
`set(MARGIN_V1_NETS) <= set(nets)` instead of equality (and in `behaviour.margin_policy`, accept `margin_v1d`).

**The RL oracle's spec** (stages 4-5 plan §3.6): `search:selfplay@<out-dir>/<name>.json`. `harness.parse_spec` accepts a
path after `@` (`resolve_path`), so the pool member and `--opponent` specs work as they are; tested in a headless
match through `harness.build_jobs` (the margin records carry `policy = {"name": "net", "model_hash": <the bundle's>}`,
`mode = act`). The behaviour lives under `docs/training/runs/` (git-ignored); to commit it, copy it to
`decision/behaviours/` after the `test_behaviour.py` `fn.w.dtype` line accepts nets (VALUE.md "Open").

## Agreement

`agree_on(holdout, behaviour, heads)`: per decision kind on the held-out games (target 0.95, ROADMAP D12):

* **margin choice**: argmax of the behaviour's `NetPolicy` over the row's effective mask == the champion's choice;
  overall, by the champion's chosen option kind (`o1` kind one-hot), by boundary reason; with the priority policy's
  agreement on the same rows beside it (for champion 0 both are 1.0: its margin choice is always the priority
  option, G4 plan §3.9).
* **fix_now / kill_now**: the sidecar heads at 0.5: accuracy, recall, precision, balanced accuracy, and the
  all-negative accuracy (the positives are rare: accuracy alone flatters a head that never fires).

Then `--bench-games` harness games of the distilled spec against `--bench-opponent` (default itself) on `--workers`:
games / s measured in the tool. `--out B` writes `B.json` and `B.md`.

## Measured (unit tests and a scratch smoke, not an evaluation)

* Synthetic set (10 planted games x 24 boundaries): one epoch at minibatch 32 lowers the cross-entropy 1.199 ->
  1.177; a 30-epoch fit on 192 rows (90 steps, minibatch 64) takes 0.10 s and reaches 0.97 train accuracy, 0.90
  held-out margin agreement (priority 0.31). About 1 ms per step at minibatch 64.
* A real shadow data game (`default`, `selfplay` preset for speed): 2 games to round 6 on park inline in 64 s
  (3 learner sides, 88 boundaries, 4 fix events, 0 kill orders by round 6); ~6.5 KB per shard, 17-25 KB per
  fork-free gzip log. A re-run with resume skips both games in 0 s.
* The distilled player (`search:selfplay@d_smoke.json`, fitted on those 88 rows) against itself, 2 games to round 10
  on park, 2 workers: 54.7 s wall = **0.037 games/s** (both sides decision players; includes the pool start). Against
  `meta`, 2 games to round 4 inline: 29 s (0.069 games/s). Reported, not asserted.

## Commands (stages 4-5 plan §5.0 S3-5; 8 workers)

```
# 1. data (overnight: ~9-12 h for 300 games at champion speed, about 35 champion games/h on 8 workers;
#    a self game has two champion sides). Re-run the same command with --resume after an interruption.
python3 -I tools/venv_run.py . tools/train_distil.py data --champion <champion behaviour> --preset <its preset> \
    --mode shadow --maps park,the_rift --games 300 --opponents "self:0.5,exploiters:@stage1:0.25,meta:0.25" \
    --workers 8 --seed 1 --out docs/training/runs/distil
# 2. fit (seconds to minutes: ~300 games x ~1.5 sides x ~250 boundaries = ~110 k rows, ~900 steps)
python3 -I tools/venv_run.py . tools/train_distil.py fit --data docs/training/runs/distil --champion <champion> \
    --name d_<champion> --out-dir docs/training/runs/distil/behaviours --holdout-frac 0.2 --seed 1 --threads 1
# 3. agreement on the held-out 20 % + the distilled player's games/s (minutes)
python3 -I tools/venv_run.py . tools/train_distil.py agree --data docs/training/runs/distil \
    --behaviour docs/training/runs/distil/behaviours/d_<champion>.json --bench-games 8 --bench-rounds 20 \
    --workers 8 --out docs/training/results/distil_<champion>
```

The RL oracle then uses `search:selfplay@docs/training/runs/distil/behaviours/d_<champion>.json`.

## Departures from §3.9 (and why)

1. `tools/train_distil.py` has a third command, `data`: `selfplay.run` cannot be the data command as it is
   (`selfplay.margin_behaviour` forces `act`, it writes no decision log, and `tools/selfplay.py` has no `run`
   command); `data` is `selfplay.build_jobs` with the champion's preset and the learner factory swapped, so it is
   `selfplay.run` with `mode = shadow` plus the logs and per-game resume. `--mode act` is offered beside the plan's
   `shadow`.
2. The heads are in a sidecar (`margin_v1d`), the behaviour carries a plain `margin_v1` bundle (the loaders refuse
   extra nets; above). In play the heads are not read.
3. The exact-rung labels are per boundary segment ("now" = before the next boundary), not per decision: the shard's
   features exist at boundaries only, and an exact rung never fires on a boundary decision.
4. The default opponent mix (`self:0.5,exploiters:@stage1:0.25,meta:0.25`) is this branch's choice; the plan names
   none.

## Open

* **Shadow vs act for a learned champion.** With `shadow` the champion's games follow the priority path at the
  margin: the distilled policy learns the champion net's choices on states the champion would not reach by its own
  margin play. For a stage-3 champion, `--mode act` (its own play) is probably the better data; for champion 0 the
  two are identical. The coordinator's call.
* **The heads are unused in play** until a consumer exists (a later `decision/` change: e.g. the distilled player
  skipping thinks whose outcome the heads predict). Today they are measured by `agree` only; the distilled player's
  exact rungs come from its own thin thinks (the `selfplay` preset).
* For a learned champion the margin agreement is near trivial with `--init-from-champion` (the trunk starts as the
  champion's net); the measurement that matters is the heads' and the distilled player's play against the real
  champion (stage 4's `league.py oracle --kind rl` confirmation).
* The data run's throughput is unmeasured at full length (the champion's preset to round 40); the 35 games/h figure
  is the stage-1 rate against `br`.
