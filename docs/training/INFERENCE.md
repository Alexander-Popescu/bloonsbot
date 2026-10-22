# Inference: numpy nets in the bot, torch export (branch `train-infer`)

G4 plan `docs/training/G4_PLAN_2026-10-21.md` §3.2 (contract), §4.2 (behaviour files), §4.5 (the margin bundle).
User decision on record: torch trains, the bot runs numpy float32 only. Nothing in play changes on this branch
(§6: byte-equal by construction; no behaviour file of `decision/behaviours/` gains weights).

## Files

| File | What |
|---|---|
| `bloonsim/decision/nets.py` | `Dense`, `MLP`, `MLPScoreFn`, `NetBundle`; the npz parser `net_fns_from_arrays`; `encode_spec` / `decode_spec`; the hashing rule `weights_digest` |
| `bloonsim/decision/behaviour.py` | `_fns_from_npz` reads both the legacy linear keys and the net keys (and accepts a file object) |
| `bloonsim/train/__init__.py` | the training package (torch inside functions only) |
| `bloonsim/train/torchio.py` | `set_determinism`, `export_mlp`, `net_spec`, `export_bundle`, `save_npz`, `npz_bytes`, `max_abs_diff` |
| `bloonsim/train/behaviours.py` | `write_behaviour`: a new behaviour file + weights, validated, loaded back |
| `tests/train/test_nets.py` | the tests below |

## Inference (`decision/nets.py`)

* `Dense(w: float32[in, out], b: float32[out])`: `x @ w + b`; arrays converted to C-contiguous float32 and made
  read-only; finite weights only.
* `MLP(layers, act="relu", out_act=None)`: `act` in `relu | tanh | sigmoid` between layers, `out_act` in
  `None | sigmoid | tanh` after the last; `MLP(x)` takes `float32[n, in]` (a 1-D row is one sample) and returns
  `float32[n, out]`. The sigmoid is the overflow-free form (`exp(-|x|)`), no warnings at +-1e4.
* `MLPScoreFn(net, model_hash)`: the `ScoreFn` protocol of `behaviour.py` (`score(features) -> float32[n]`), one
  output. `PlanPrior` / `CheapPrior` take it wherever they take a `LinearScoreFn` today (`plan_prior`,
  `threat_prior`, `eco_choice` read `fns[hook].score(...)`).
* `NetBundle(kind, spec, nets, model_hash, features)`: several named nets of one hook (`bundle["state"]`); the
  consumer composes them (the margin policy's `NetPolicy` is `train-value`'s, §3.8). Kind `margin_v1` is checked
  structurally on load: nets exactly `joint, option, state, v_lives, v_win`; `joint.in = state.out + option.out`;
  `v_win.in = v_lives.in = state.out`; `joint`, `v_win`, `v_lives` one output each.

## The npz format

Per net hook, in the behaviour's `<name>.npz`:

| Key | Array |
|---|---|
| `<hook>/<net>/l<i>.w` | float32[in, out] (`torch.nn.Linear.weight.T`), `i = 0 .. L-1` contiguous |
| `<hook>/<net>/l<i>.b` | float32[out] |
| `<hook>/__spec__` | uint8: canonical JSON `{"kind": "score" \| "margin_v1" \| ..., "nets": {"<net>": {"act": "relu", "out_act": null}}, "features": "<version>", "trained": {...}}` |

Kind `score` = exactly one net with one output -> `MLPScoreFn`; any other kind -> `NetBundle`. The legacy keys
`<hook>.w` / `<hook>.b` still build `LinearScoreFn` exactly as before (`test_alt.npz`). Refused on load
(`ValueError`, the file name in the message): an unknown hook; net arrays without a spec; a spec net without
`l0.w`; a `.w` without its `.b`; any key the spec does not account for (an extra net, a layer gap); a shape mismatch
between layers or a bias of the wrong length; an unknown activation; a `score` hook with two nets or two outputs; a
hook with both linear and net keys; a spec that is not uint8 JSON with a `kind` and non-empty `nets`.

## Hashing

`Behaviour.hash` = sha256(canonical JSON) + `\0npz\0` + the weights digest, unchanged: the digest is sha256 over
every array sorted by name, each as name bytes then its bytes, float32 for every array and **uint8 for a
`__spec__` array** (so the provenance in the spec is part of the hash). A net hook's `model_hash` is the same rule
over that hook's keys only, first 16 hex digits; `champions.stamp` records it per hook (`weights`), as it does for
the linear functions. Pinned in the tests: `default` `d67d84f9...5989` (no weights), `test_alt`
`abc42a37...20d0` with `plan_prior` model hash `58a2836ddb2271ba` (the values of main `bf37590`).

## Export (`bloonsim/train/torchio.py`, torch inside functions only)

```python
from bloonsim.train.torchio import set_determinism, export_bundle, save_npz, max_abs_diff
set_determinism(seed, threads=1)          # torch.manual_seed, use_deterministic_algorithms(True), set_num_threads
arrays = export_bundle({"main": seq}, "plan_prior", kind="score", features="plan_v1", trained={"seed": 1})
arrays |= export_bundle(margin_nets, "hold_value", kind="margin_v1", features="s1/o1")
save_npz(path, arrays)                    # or write_behaviour(..., arrays=arrays)
```

`export_mlp(seq, hook, net)` accepts `nn.Sequential(Linear, act, Linear, ..., Linear[, Sigmoid | Tanh])` (also a
bare `Linear`; `Identity` / `Dropout` skipped), one hidden activation kind (`ReLU`, `Tanh`, `Sigmoid`); anything
else raises. `net_spec(seq)` gives the spec entry. `npz_bytes` writes an `np.load`-able npz with deterministic bytes
(sorted members, stored, fixed zip timestamps: `np.savez` stamps the wall clock), float32 weights and uint8 specs:
two exports of the same weights are byte-equal files.

## New behaviours (`bloonsim/train/behaviours.py`)

```python
write_behaviour("c1", base="default", overrides={"counter.table": "v1", "counter.seed_fixes": True},
                arrays=arrays, doc="stage-2 candidate ...")   # -> decision/behaviours/c1.json (+ c1.npz)
```

* The file = the base's data (doc / note keys replaced: `doc` given, `note` names the base and its hash) with the
  dotted overrides set (new keys allowed), `name`, `version` (the base's unless given).
* Weights: `arrays=None` keeps the base's arrays; given arrays replace the base's **per hook** and keep the others;
  `inherit_weights=False` drops the base's. No arrays -> no `.npz` (a stale one is removed on `overwrite=True`).
* Validated in memory before anything is written (the round-22 tolerance rule, finite values, every weights
  refusal above), then loaded from disk through `load_behaviour`; the loaded hash must equal the in-memory one.
* Refused: the name `default` or any target resolving to `decision/behaviours/default.json` (champion 0 is never
  edited, §4.2); names outside `[A-Za-z0-9_-]+`; an existing file without `overwrite=True`; overriding `name` /
  `version`, a block by a scalar or a scalar by a block; non-JSON or non-finite values; an empty doc.
* `out_dir=` (default `decision/behaviours`) lets tests write elsewhere.

## Determinism

* The bot side imports no torch: an AST scan (no `torch` or `bloonsim.train` import under `bloonsim/decision/`,
  torch imports in `bloonsim/train/` only inside functions, nowhere else in `bloonsim/`) and a subprocess that
  imports the decision layer and the train package's numpy side and loads a behaviour, then checks
  `"torch" not in sys.modules`.
* Same weights + same input array -> bit-equal outputs in every process (tested in a second process on a written
  behaviour: hash, model hashes and outputs equal).
* `x @ w` goes through BLAS (Accelerate on this machine). A row's result can differ by about 1 ULP between batch
  shapes (measured: up to 6e-8 on a 192 -> 64 -> 1 net, 64 rows at once vs one at a time; bit-equal for the wider
  layers). Rule for consumers: score all candidates of one decision in **one call** (the margin policy's K options,
  the prior's plan list), never compare scores computed in different batchings, and break ties by a stable key as
  the hooks already do.

## Numbers

* numpy vs torch (relu / tanh hidden, none / sigmoid / tanh out, 1-4 layers, up to 190 -> 256 -> 128, a two-net
  bundle and a margin_v1 bundle): every max abs difference < 1e-5 (the test bound).
* A margin-sized bundle (F = 184, G = 24, K = 10; 110 915 parameters with the §4.5 widths, the "~80 k" of §3.8 is
  the state encoder alone): the full policy pass (state, option, joint over K, both heads, mask) p50 0.037 ms,
  p95 0.038 ms on this machine (printed by `test_margin_bundle_inference_time`, not asserted).
