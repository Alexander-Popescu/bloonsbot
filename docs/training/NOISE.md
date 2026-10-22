# Observation and belief noise (branch `train-noise`, 2026-10-22)

G4 plan §3.4. Two independent hooks for training and robustness runs. Both are off by default: an empty spec
builds nothing and changes nothing (byte-equal play), and neither is ever part of a champion's play preset.

| Hook | Where | What it perturbs | Seeded by | Stamped in |
|---|---|---|---|---|
| Observation noise | `bloonsim/eval/noise.py` (`NoisyPlayer`, `ObsNoiseSpec`) | what a harness player is shown: the opponent's cash / income, the opponent's towers | (match seed, side) | the game record's `noise` (`{"bot": row, "opp": row}`) |
| Belief noise | `bloonsim/decision/noise.py` (`perturb_belief`), one call at the end of `belief.build_belief` | what the forks assume: the opponent's cash / income in the scrubbed fork clone | (match seed, tick, side, consumer) | `compute_hash` (`SearchConfig.belief_noise` is a compute field) |

## Observation noise

Spec: `ObsNoiseSpec.parse("cash_lag:0-4,cash_sigma:0.05,income_sigma:0.05,tower_lag:0-30")`. Items are separated
by `,` `;` `+` or spaces; a range is `lo-hi`, a single value `v` means `v-v`.

* `cash_lag: lo-hi` (seconds): extra staleness of the opponent's shown cash and income. The lag is drawn once per
  game as a whole number of ticks in `[lo x 60, hi x 60]`. At tick t the player is shown the value the wrapper saw
  at its latest observation at or before `t - lag`, or the earliest one it has while the history is shorter.
* `cash_sigma: s`, `income_sigma: s`: the (lagged) value times `1 + z`, `z ~ N(0, s)` clipped at +-3 s. One draw
  per sync: the factor is re-drawn when the lagged true value changes and kept while it does not. A hidden value
  (None) stays None. `s` must be below 1/3, so the factor stays positive.
* `tower_lag: lo-hi` (ticks, drawn once per game): a new opponent tower is left out of `opponent_board.towers`
  until `lag` ticks after the wrapper first saw it, and a new upgrade shows the tower at its previous tiers until
  `lag` ticks after the upgrade was first seen. A sold tower disappears at once.

Mechanics. `eval.players.player()` reads the params `obs_noise` (spec) and `obs_noise_seed` (the match seed) and
puts `NoisyPlayer(inner, spec, seed)` between the `Recorder` and the player. The wrapper hands the player an edited
copy of each Observation (`dataclasses.replace`); the match and the true Observation are never touched, and the
Recorder still sees the true Observation (its leak count is unchanged). Attributes the wrapper does not own are
read from and written to the wrapped player (`log_sink`, `bind_match`, `cfg`, `name`), so logs, binding and
loadouts work as before. RNG: `SeedSequence([match seed, side, 0x6e6f])` spawns three `Generator(PCG64)` streams
(the per-game lags, the cash factor, the income factor), so each knob's draws do not depend on the others being on.
The side comes from `MatchInfo.player` at `reset`.

Harness and CLI. `EvalConfig.obs_noise` (the evaluated bot) and `EvalConfig.obs_noise_opponent` (the opponent):
`build_jobs` validates both once and passes the canonical text to `player_spec(noise=(spec, match seed))`. An empty
spec adds no params. Ablation variants inherit the bot's spec, so the paired games see the same noise.
`tools/evaluate.py --obs-noise SPEC --obs-noise-opponent SPEC`.

Report row (`NoisyPlayer.noise_row()`, copied to the record): `spec`, `seed`, `side`, `cash_lag_ticks`,
`tower_lag_ticks`, `cash_redraws`, `income_redraws`, `observations`, `cash_changed` (observations whose shown cash
or income differed from the truth), `towers_withheld`, `upgrades_withheld`, and `digest` (the first 16 hex digits
of a sha256 over the shown (tick, cash, income, tower count) sequence).

Limits (by design of this first version):

* Events are not delayed. Opponent `tower_placed` / `tower_upgraded` events still arrive on time; no decision code
  reads them today (checked 2026-10-22: nothing under `bloonsim/decision` or `bloonsim/players` does).
* A bound decision player (`bind_match`) builds its fork clones from the match state (the B4a gateway
  `belief_from_match`): the opponent's towers in the forks are the true ones whatever `tower_lag` says. The
  opponent's cash and income in the clone come from the belief, which reads the noisy Observation, so cash noise
  does reach the forks. To perturb the forks directly, use the belief noise.
* Per-game lags, not per-event lags.

## Belief noise

`SearchConfig.belief_noise: str = ""`, e.g. `"cash:0.10+income:0.05"` (kinds `cash`, `income`; half-widths in
`[0, 1)`; separators `+` `,` `;` `/` or spaces, but inside a preset string, whose own separator is `,`, write
`+`: `preset("default,belief_noise=cash:0.1+income:0.05")`). At the end of `build_belief`, when the field is set,
`perturb_belief(b, me, spec, key)` multiplies the opponent's cash and income in the clone by `1 + u`,
`u ~ U[-s, s]` per component, with `key = (ms.config.seed, ms.tick, me, consumer)` (`consumer` = `"vuln"`, `"kill"`,
...). The draw is `Generator(PCG64(SeedSequence(entropy(key))))`, where `entropy` writes integers as 64-bit words and
strings as their UTF-8 bytes (no `hash()`), salted with `0x6265`. Two uniforms are always drawn in the order
(cash, income), so a cash-only spec draws the same cash factor as a cash + income spec. Nothing else in the clone
changes. The clone is built in the deciding process, so the draw is the same on any fork-worker count and in any
process.

`tools/evaluate.py --belief-noise "cash:0.10,income:0.05"` writes `belief_noise=<canonical>` into the bot's preset
(through `harness.variant_spec`: decision-player bots only; a `--behaviour` is folded into the spec). Ablation
variants, version stamps and the decision logs therefore carry it, and the compute hash differs from the noiseless
bot's.

## Byte-equality and tests

`tests/decision/test_noise.py`:

* Empty specs: no wrapper (`wrap` returns the player itself, `player()` builds none for `obs_noise=""`), no params,
  no `noise` key in the record. The 2-game harness run (`search:off` vs `easy`, park, seed 5, rounds 6) reproduces
  the records of main `6c7dbdd` (`versions` left out: adding the field moves every `compute_hash`, as every new
  `SearchConfig` field did before). `build_belief` with `belief_noise=""` gives the clone of main (equal
  `state_digest`). The digest fixtures (`actions_digests.json`, `golden_digests.json`, the decision log fixtures,
  `tests/live`) are checked by the gate's own tests.
* Planted perturbations, each failing when its code path is disabled (checked by mutation on 2026-10-22): the
  lagged cash / income equal the history's value; the sigma factors stay inside +-3 sigma, are drawn once per true
  value and again on a change, and are reproducible per (seed, side); a new tower appears `lag` ticks after it was
  first seen and an upgrade shows the old tiers until then; `build_belief` with a spec changes exactly the
  opponent's cash and income by the keyed draw, for both the `vuln` and the `kill` consumer.
* Determinism: a 2-game run with both specs set gives equal records on 0 and 2 workers (the 2-worker games run in
  spawned processes) and a noise row per player.

Evidence on the branch (scratch run, not a test): the 2-game run `search:default,kill_finder_forks=6,vuln_forks=6`
vs `meta` (park, seed 5, rounds 6; the kill and threat thinks call `build_belief`) also gives the records of main
`6c7dbdd` with the field present and empty.
