# The opponent-type prior (stage 5, data side)

Branch `train-optype-data`; design of record `docs/training/G4_STAGES45_PLAN_2026-10-23.md` §3.4 / §4.5 / §5.2.
Code: `bloonsim/decision/optype.py` (online: features, tracker, posterior, the hook's loader),
`bloonsim/train/optype.py` (labels, rows, tables, fit, evaluation, export), `tools/train_optype.py` (CLI); tests
`tests/train/test_optype.py`. Since `train-optype-hooks` (§3.5, section "Hooks" below) a behaviour with
`optype.enabled` feeds the posterior into the cash model, the threat order, `s2` and the kill budget; default play
(no `optype` key in `default.json`) reads none of it and is byte-equal.

## Types and labels

`TYPES` (K = 6, pinned order): `farmer`, `banker`, `early_rusher`, `trigger_rusher`, `eco_rusher`, `heavy_rusher`.
Labels = the pool member of each game, from the stream tag's head (`<member>|<job tag>`): `MEMBER_TYPES` in
`train/optype.py`, `br_bank*` -> banker, `br_trig_*` -> trigger_rusher, a genome by its genes (bank -> banker, trigger
-> trigger_rusher, `kill_finder_forks >= 120` -> heavy_rusher, else eco_rusher; the genome dict or the `br:` spec's
`bank_until` / `trigger` / `kill_finder_forks`). Every member of the committed `exploiters.json` has a type (tested).
Human recordings get `unknown` (-1).

## Features `t1` (T = 36, `OPTYPE_FEATURE_NAMES`)

From the bot's `OpponentBelief` (public attributes only) and the Observation, plus a per-match `TypeTracker`
(our own Tower Boost uses and large spends, the opponent's income / banked payouts when each rush cluster was first
seen). In order: round / 30; payouts since their last eco send / 10 and a none-yet flag; eco waves in the last 3
payouts / 6; mean income per dollar of their last 5 waves x 25; income lo / hi / 1000; eco gained over the last 5
payouts / 100; cash lo / hi / width / 5000 and a cash-shown flag; the eco-rule regime one-hot (eco / banking);
waves, eco waves, non-eco waves seen / 20; their send spend / 5000; rushes / 4, first / last rush round / 30, last
rush cost over their income / 4, a boosted-rush flag, log1p(max wave RBE) / 10; defence towers / 8, max tier / 4,
defence spend / 5000, farms / 4, bank flag, round starts of their oldest farm / 30; their Tower Boost / Bloon Boost /
Red Hot Spikes uses / 3; a rush within 30 s after our Tower Boost use / after a spend >= 50 % of our cash; their
lives / 150. Map and side are not features (per-map base rates are in the spec: `base_rates_by_map`).

Definitions (`decision/optype.py` docstring): an eco wave buys >= 0.035 income per dollar (`lenient`
`eco_send_min_ratio`); a **rush** is a `belief.rush_clusters` cluster whose non-eco sets cost >= max(250, their
income when first seen); the regime is `banking` from round 6 at >= 2 payouts without an eco send (the `lenient` eco
rule). The constants are pinned equal to their sources (`bounds.json`, `RushDetector`, `counters.CALENDAR`).

## Posterior

`TypePosterior(fn, alpha=0.3)`: `l_0 = log(base rates)`, `l_t = (1 - a) l_{t-1} + a logits(x)`, `p = softmax(l_t)`;
without weights `p` = the base rates forever. `p_rush(k)` / `expected_rush_cost_over_income()` mix the spec's
per-type tables by `p` at the current round bucket; `row()` is the decision record's `optype` group.

## The hook (§4.5)

npz keys `optype/main/l<i>.w|b` + `optype/__spec__` (`kind: classify`, `features: t1`, `types`, `base_rates`,
`base_rates_by_map`, `tables`, `trained`). `decision.optype.load_optype_fn(npz)` builds the `ClassifyFn`
(`score(x) -> float32[n, K]` logits; a `w` property = the first layer, for `test_behaviour.py`'s `fn.w.dtype`
scan of every behaviour's functions) without `behaviour.py`, which does not know the hook. What
`train-optype-hooks` adds to `bloonsim/decision/behaviour.py` (tested here with a monkeypatched `HOOKS`):

```python
HOOKS: tuple[str, ...] = (..., "line_proposal", "optype")          # 1. the hook name

# 2. in _fns_from_npz, right after  out: dict[str, Any] = dict(net_fns_from_arrays(arrays, HOOKS, source=source))
    if "optype" in out:
        from bloonsim.decision.optype import ClassifyFn

        out["optype"] = ClassifyFn.from_bundle(out["optype"])

# 3. CheapPrior
    def optype(self, map_name: str | None = None) -> Any:
        """The opponent-type posterior of this behaviour (None when ``optype.enabled`` is off)."""
        if not bool(self.b.get("optype.enabled", False)):
            return None
        from bloonsim.decision.optype import TypePosterior, optype_fn_of

        return TypePosterior(optype_fn_of(self.b.fns), alpha=float(self.b.get("optype.alpha", 0.3)),
                             map_name=map_name)
```

`tools/train_optype.py export` refuses until line 1 exists (a behaviour with these weights would not load). All three
landed with `train-optype-hooks` (export works on main from then on).

## Rows, tables, fit, evaluation

* **Rows**: every stream replayed on the C++ engine, the bot side (`bot<k>` in the tag) observing every 6 ticks
  from tick 0 (never the late-start path), a row every 4 s from round 2 (`x`, `y`, `round`, `tick`, `match`,
  `side`, `rush_next` = payouts to the next rush the belief sees). Spawn pool; 0 / N workers and a second process
  give the same digest (tested). File: deterministic npz, schema 1, `__meta__` JSON with one entry per match
  (tag, member, type, seed, map, side, the seen rushes).
* **Tables** (`fit_tables`, also embedded in the fit's spec): per type x `counters.CALENDAR` bucket (+ `all`):
  `p_rush` within 1 / 3 / 6 payouts, cost over income p50 / p75, banked payouts p50, banked share p50, families
  (`family_key`: the non-eco sets without numbers, `|boost`; spacing and camo / regrow are not observable from the
  seen waves, so `family_key(plan_family(plan))` maps a lattice plan to the same key), and the §4.6 `by_type`
  suggestion (`rush_income_mult` = p75 cost / income, `bank_k` = p50 banked payouts, `bank_frac` = p50 share).
* **Fit**: `Linear(36, 32) ReLU Linear(32, 6)`, cross-entropy with balanced class weights (`--class-weights none`
  for calibration), standardisation folded into layer 0, full-batch Adam 300 epochs; identical bytes with
  `--threads 1` (tested).
* **Eval**: raw and smoothed (the posterior replayed along each match): accuracy, macro-F1, log loss vs the
  base-rate predictor, ECE, farmer-vs-rusher by round bucket; the confusion at r13; the top type at r13 per match;
  for unknown rows the entropy by bucket and the agreement with `docs/training/optype_human_labels.json`.

```
tools/train_optype.py rows --streams docs/training/data/stage1/stage1.streams.pkl --out docs/training/data/stage5/rows.npz --workers 8
tools/train_optype.py fit --rows docs/training/data/stage5/rows.npz --split train --out docs/training/runs/stage5/optype_t1.npz --seed 1 --threads 1
tools/train_optype.py eval --rows docs/training/data/stage5/rows.npz --split holdout --npz docs/training/runs/stage5/optype_t1.npz --md docs/training/results/stage5_optype.md
tools/train_optype.py tables --rows docs/training/data/stage5/rows.npz --out docs/training/results/stage5_tables.json
tools/train_optype.py export --npz docs/training/runs/stage5/optype_t1.npz --name t1_data      # after train-optype-hooks
```

## First look at the stage-1 data (branch check, not the stage's run)

380 streams -> 53 347 rows in 65 s at 4 workers: banker 140 matches / 20 185 rows, heavy_rusher 120 / 16 124,
trigger_rusher 80 / 11 514, eco_rusher 40 / 5 524; **no farmer and no early_rusher game** (stage 1 measured only
`br:*` members and `checkpoint_banker`). Fit on the train split (191 matches, 27 301 rows): 1.7 s. Held-out (189
matches): smoothed accuracy 35 % overall, 36 % at r13 (chance over the 4 present types about 25 %, always answering
banker, the base-rate argmax, is right on 36 % of the held-out rows), 45 % at r25; log loss above the base-rate predictor at every bucket (1.41 vs 1.31 overall);
ECE 0.07; top type at r13 = label in 63 / 189 matches. The §5.2 bar (70 % at r13, log loss below the base rates)
is not met on this data: the stage-1 members are one kill-finder rusher with one gene changed, and the gene
(bank round, trigger kind, fork budget) is mostly invisible until it fires. What would settle it: rows from the
scripted farmer / early-rush members (`greedy_farm`, `bank_farmer`, `early_rush`, `br_greedy_early`: the
mixture `s5` games of §5.2 step 4 or a short exploitability run of those members with `--streams-out`), and a
`--class-weights none` fit for the log loss.

## Not built here

`rows --shards` (self-play shards hold features, not action streams: nothing to replay the belief on); `tables`
takes the rows file, not the streams (the rush events ride in the rows: one replay serves both).

## Hooks (branch `train-optype-hooks`, plan §3.5)

Code: `bloonsim/decision/optype_hooks.py` (what the consumers share), `behaviour.py` (`HOOKS` + `optype`,
`_fns_from_npz` wraps the classify bundle, `CheapPrior.optype / optype_on / optype_view / typed_prior /
optype_compute_table`, `PlanPrior.mode = "typed"`), `bounds.py` + `bounds.json` version 4 (`by_type`,
`OpponentCashModel.estimate(type_posterior=)`, `TypedCashModel`), `rushes.Lattice.plans` (the `typed` branch),
`features.py` (`s2`), `player.py` (the posterior, the tracker, the compute), `declog.py` (the `optype` group),
`tools/optype_audit.py`; tests `tests/decision/test_optype_hooks.py`, the planted behaviour
`tests/decision/fixtures/optype_test.json` + `.npz` (two of their farms -> p(farmer) = 0.9).

**Params** (all read with `.get`, none in `default.json`: absent = today's play, byte-equal):

| param | default | what |
|---|---|---|
| `optype.enabled` | false | the player builds `TypePosterior(fns["optype"], alpha)` (base rates forever without weights) and a `TypeTracker` at reset (interval belief only) |
| `optype.alpha` | 0.3 | the posterior's smoothing per update |
| `optype.floor` | 0.15 | a type below it is implausible (the cash model's max skips it) |
| `optype.act_floor` | 0.6 | the top type must hold this before the compute changes |
| `optype.bounds` | false | (a) the typed cash estimate |
| `optype.order` | false | (b) the typed threat order |
| `optype.order_floor` | "tags" | its coverage floor (`forkprior.floor_slots` spelling) |
| `optype.compute` | false | (d) a table `{type: {kill_save_payouts, kill_finder_forks_mult, kill_period_s_mult}}`, or `true` = `DEFAULT_COMPUTE` (farmer 4 / x2 / x0.5, banker 3) |
| `optype.features` | false | (c) `s2` for the margin policy (train-followups: the arbiter feeds `s2`, `NetPolicy` needs an `s2/o1` bundle) |

**Where the posterior is updated.** The tracker observes every observation right after `belief.update(obs)` in
`SearchPlayer._act`; the posterior is updated once per threat think in `_prep_threat` (`type_features(belief, obs,
me, gd, tracker)`, before the CASH_PROJECTION query). With `optype.bounds` the player then sets `belief.type_view`
(an `optype_hooks.TypeView`: p and the floor), which `bounds.live_estimate` reads (memo key extended by the view):
every live consumer of the opponent's cash (CASH_PROJECTION, the vuln belief state's `p.cash`, the early rule, the
signatures) sees the same typed number; `_cash_model()` hands the checkpoint schedule a `TypedCashModel`.

**(a) The typed estimate** (`OpponentCashModel.typed_estimate`, DESIGN §9.6: the plan's "§9.5", taken by the
planner results). For each plausible type (`p >=
floor`; the top type when none; plus `eco_rusher` = today's preset when the plausible types hold less than `1 -
floor`, so a single type never sets the number below 85 % mass) the estimate with `by_type[t]`'s overrides; the
result is the maximum. Hidden cash: the whole estimate under the overrides (rush cap, banking regime, banked share).
Measured cash (memory visibility, the design of record): "now" is the shown value and never moves; ahead, a type's
projection is its `bank_frac` x every payout (at most every payout, today's), so p(farmer) = 0.9 lowers the
checkpoints' projection and nothing can raise it. When the maximum equals today's estimate, today's object is returned
(no tag); else `CashEstimate.type` names the type and `parts` gains `type_floor`. Invariants (tested on the
`test_bounds` park snapshots, measured and hidden, now and two rounds ahead, seven planted posteriors, floors 0.15 /
0): never below the belief's `lo` nor the measured cash, never above the worst case; uniform or floor 0 on the
measured path = today's exactly; every entry today's = today's on both paths; p(banker) = 0.9 raises the hidden
estimate to at most the worst case. `by_type` sits beside `presets` (not inside `lenient`) so the preset hashes
(`champions.json` champion 0, `declog.opponent_model_hash`) are those of version 3.

**(b) The typed order** (`PlanPrior(mode="typed")`, `CheapPrior.typed_prior`). The threat LATTICE query (only: the
kill lattice keeps the behaviour's `plan_prior`) gets `prior=` a typed prior with main's formula fields (the cut
list is the untyped one; the native build runs, `fn` is None), `ctx` = (top type index, p rounded to 2 decimals:
the lattice memo and the plan cache key on it), `net` = `TypedOrder` (the hook spec's per-type family tables, mixed
by the rounded p), `fn_hash` = `typed:<tables sha16>`. `Lattice.plans` scores every plan of the cut list `sum_t p_t x
families[t][bucket or all][family_key(counters.plan_family(plan))]` and reorders it with `forkprior.learned_order`
under `optype.order_floor`; `RushPlan.prior` = the score (`ForkRecord.order.prior_score`). Tested: the set equal,
the floor slots kept, a planted family moved to the first free slot, a zero table = the cheap order; `b3:base` with
the order alone: 0 verdict diffs before divergence (`replay_decisions.compare_behaviours`).

**(c) `s2`** (`features.py`): `STATE_FEATURE_NAMES_S2 = s1 || optype_p_<type> x 6 || optype_p_rush3,
optype_rush_cost_income` (F2 = 214, names pinned by sha `6395e7c4962bf3e8`, the `s1` prefix and its sha unchanged,
`FEATURES_VERSION` stays `s1`); `state_features_s2`, `type_extension(posterior)`, `upgrade_s1(x, base_rates,
p_rush3, cost)` / `downgrade_s2` (round trip byte-equal).

**(d) The typed compute** (`_optype_compute`): above `act_floor` the top type's entry: `_prep_curve`'s levels =
max(today's `kill_save_payouts`, the entry's) (the attacker cash follows), `_prep_kill_query` grants `forks x mult`
(the ticks cap x mult too), `_kill_step`'s period x `kill_period_s_mult`; never fewer forks or a slower period
(clamped). The curve row carries `optype` only when typed. Tested on the round-18 `test_spend` board: p(farmer) =
0.9 -> 4 levels, 48 forks, period 1.5 s; p = 0.5 -> 2 levels, 24 forks, 3 s.

**The record.** `DecisionRecord.optype` (absent when off) on every decision record of an optype behaviour: `p`,
`type`, `updates`, `alpha`, `model_hash`, `floor_types`, `consumers`, `overrides`, `kill_grant` (the latest typed
kill think's want / granted forks), `cash` (`typed` / `untyped` live estimate, the type that set it, the regime):
what the §5.2 step-6 stop rule ("the posterior changes no decision") reads.

**Costs** (this machine, one thread, `test_bounds` park snapshots r4 / r8 / r13 / r18, p50): the posterior update
84 / 159 / 247 / 276 us per threat think; the live estimate (once per belief update, memoised) measured 7-29 us
untyped vs 10-32 us typed, hidden cash 13-56 us vs 97-368 us (uniform: six types) / 32-124 us (p(farmer) = 0.9);
the checkpoint projection two rounds ahead measured 146-325 us vs 169-349 us, hidden 158-380 us vs 0.93-2.28 ms
(uniform). No fork, no tick: the typed consumers change what is forked, not the fork cost.

**`tools/optype_audit.py --eval <evaluate.py --json> --logs <log dir> [--out md] [--seed 1] [--boot 2000]`**: per
arm and game the defence spend by r13 / r18 / r22 (emitted `fix`, `build` and reaction buys, by their cost), the eco
(`cash + 20 x income`) at r13 / r22, kills sent (`send_plan`) and their rounds, the posterior's top type at r8 / r13 /
r18 vs the member's label (`train.optype.type_of_member`), held-deaths (`tools/death_audit.py`); per variant the
paired variant - base difference per game, overall and per member / type, mean + seeded bootstrap 95 %.

**Stage-5 commands** (plan §5.2, 8 workers; the coordinator's):

```
# day, < 1 h: rows (+ the league's measurement streams when they exist)
python3 -I tools/venv_run.py . tools/train_optype.py rows --streams docs/training/data/stage1/stage1.streams.pkl --out docs/training/data/stage5/rows.npz --workers 8
# minutes: fit, evaluate, tables
python3 -I tools/venv_run.py . tools/train_optype.py fit --rows docs/training/data/stage5/rows.npz --split train --out docs/training/runs/stage5/optype_t1.npz --seed 1 --threads 1
python3 -I tools/venv_run.py . tools/train_optype.py eval --rows docs/training/data/stage5/rows.npz --split holdout --npz docs/training/runs/stage5/optype_t1.npz --md docs/training/results/stage5_optype.md
python3 -I tools/venv_run.py . tools/train_optype.py tables --rows docs/training/data/stage5/rows.npz --out docs/training/results/stage5_tables.json
#   copy stage5_tables.json "by_type" into bounds.json by_type.lenient (version 4) by hand; then t1 (a scratch call):
#   write_behaviour("t1", base=<champion>, overrides={"optype.enabled": True, "optype.bounds": True, "optype.order": True,
#                   "optype.compute": True, "optype.features": False}, arrays=train.optype.optype_arrays(optype_t1.npz))
# minutes: the mixture with the farmer-type scripted members (train-mixture's tool)
python3 -I tools/venv_run.py . tools/mixture.py build --champion <id> --name s5 --meta uniform --include greedy_farm,bank_farmer,checkpoint_banker
# OVERNIGHT 1 (240 plays, about 7 h): the paired evaluation vs the mixture
#   the base arm is search:default,behaviour=<champion> (plain search for champion 0), never search@<champion>:
#   the @ suffix overrides the ablation's behaviour= and both arms would play the champion (harness refuses it)
python3 -I tools/venv_run.py . tools/evaluate.py --bot search:default,behaviour=<champion> --opponent mixture:s5 --ablate "behaviour=t1" --max-games 120 --no-sprt-stop --workers 8 --seed 51 --log-dir docs/training/runs/stage5/eval_s5 --json docs/training/runs/stage5/eval_s5.json --md docs/training/results/stage5_eval_s5.md
# OVERNIGHT 2 (240 plays, about 7 h): the same vs br
python3 -I tools/venv_run.py . tools/evaluate.py --bot search:default,behaviour=<champion> --opponent br --ablate "behaviour=t1" --max-games 120 --no-sprt-stop --workers 8 --seed 52 --log-dir docs/training/runs/stage5/eval_br --json docs/training/runs/stage5/eval_br.json --md docs/training/results/stage5_eval_br.md
# minutes: the audits -> stage5_audit.md
python3 -I tools/venv_run.py . tools/death_audit.py --eval docs/training/runs/stage5/eval_s5.json --logs docs/training/runs/stage5/eval_s5
python3 -I tools/venv_run.py . tools/optype_audit.py --eval docs/training/runs/stage5/eval_s5.json --logs docs/training/runs/stage5/eval_s5 --out docs/training/results/stage5_audit.md
python3 -I tools/venv_run.py . tools/optype_audit.py --eval docs/training/runs/stage5/eval_br.json --logs docs/training/runs/stage5/eval_br --out docs/training/results/stage5_audit_br.md
```

Optional third arm (plan §8 Q3): `optype.bounds = false` (order, compute only) as a second `--ablate` behaviour.

**Open.** (1) `s2` reaches the margin policy since train-followups (`docs/training/VALUE.md` "`s2`"). With
`optype.features` the arbiter computes `state_features_s2` (the player's posterior). `NetPolicy` accepts only an
`s2/o1` bundle with F2 = 214, and the self-play shards say `s2`. `train/data.py load_dataset(features="s2",
base_rates=...)` upgrades `s1` shards with `features.upgrade_s1` and refuses `s2` shards for an `s1` model. Still
open: the trainer (`loop.py` / `model.py` / `train_value.py`) builds `s1` nets only, so no `s2` bundle can be trained
yet, and the plan keeps `optype.features` false until one is. (2) The posterior is updated per threat think only: with `threat_schedule =
"checkpoints"` (thinks-off self-play) it moves once per checkpoint round. (3) The `by_type` numbers are the plan's
hand-set values until the coordinator copies the fitted tables in.
