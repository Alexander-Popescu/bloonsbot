# The opponent-type prior (stage 5, data side)

Branch `train-optype-data`; design of record `docs/training/G4_STAGES45_PLAN_2026-10-23.md` §3.4 / §4.5 / §5.2.
Code: `bloonsim/decision/optype.py` (online: features, tracker, posterior, the hook's loader),
`bloonsim/train/optype.py` (labels, rows, tables, fit, evaluation, export), `tools/train_optype.py` (CLI); tests
`tests/train/test_optype.py`. **No decision path reads any of it yet**: default play is byte-equal;
`train-optype-hooks` (§3.5) wires the posterior into the cash model, the threat order, `s2` and the kill budget.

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

`tools/train_optype.py export` refuses until line 1 exists (a behaviour with these weights would not load).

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
