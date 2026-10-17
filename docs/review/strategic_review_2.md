# Strategic review 2: bloonsBot (2026-10-17)

Second independent review, after the real-trace verification rounds (verify1, verify2, seg-a/b) were merged into
main at `36e50b4`. Scope: the logic of the plan, the simulator's fidelity claims, the decision layer, the C++
speed-up plan, the live I/O layer, tests and process. Read-only; nothing was built or run. Sources: every file in
`docs/`, `research/strategy/`, `research/economy_and_rules.md`, `research/bloon_sends.md`, the whole of
`bloonsim/` (engine, match, decision, analysis, fast, cpp, screen, replay, trace), `tests/`, `tools/`, git history.

User decisions taken on this review (2026-10-17):
- Private matches may be recorded (read-only recorder); **every match type** will be checked with the recorder.
- **No libm effort** (double-rounded trig stays).
- The C++ engine must be **exact to the game**; the Python reference stays the spec, verified by traces, and the
  C++ engine targets a frozen semantics snapshot that moves only when a trace-verified change lands.
- Clean up the repository and move planning and docs onto the roadmap below.

---

## 1. What exists and how solid it is

Keep as is:
- **Data layer and engine spec.** Every number comes from `game_data/`; `engine_semantics.md` is read from the
  binary with addresses; the trace recorder (`tools/trace/recorder.cpp`) turned "confirmed by reading" into
  "confirmed by observation" for the combat loop.
- **Combat fidelity.** Bloons, paths, world float32 grid, targeting, weapon timing, projectiles, children and
  overkill, most statuses and all 21 towers' attacks match two real Sandbox traces tick for tick.
- **Engineering discipline.** Plain-data state, deterministic ids, digests, fork, named unknowns, differential
  tests between engines, a diff tool reporting the first divergent tick.

Claims that are narrower than they sound:

| Claim | What it actually covers |
|---|---|
| "All 21 towers verified" | Sandbox only, local slot 1 only, tower RNG seeds copied from the game (`trace/diff.py` `--no-sync-rng`), cash/income/power trackers excluded from the diff in Sandbox (`trace/diff.py:174, 489-493`), one 2.4k-tick gap, a state wipe before the final segment |
| "Economy and rounds confirmed" | Static disassembly only. No real Assault match has ever been diffed. Income timer, send cost and eco, queue head timing (G4), round-start rule, host slot, boost ready tick (900 vs 901), Tower Boost, Bloon Boost, Red Hot Spikes, sent-MOAB half health, camo/regrow unlock offset, bank: zero dynamic evidence |
| "C++ engine at 18k-700k ticks/s" | `bloonsim/fast/bridge.py` `NATIVE_TOWERS = False` on main: any state with a tower runs the Python tick. 700k is an idle field. The tower port (stage 2a) covered five towers at low tiers, roughly 15-20 % of the Python tower/task/status surface, and predates the 10-17 trace fixes |
| "SearchPlayer 6-4 vs meta" (`docs/decision/DESIGN.md` §5) | Scripted matches are deterministic: 10 games = 5 maps x 2 sides with zero variance. The tables cannot rank configurations |
| "Perception at 10 Hz, recall 0.71" | Synthetic frames from the project's own UI (`docs/io/README.md`). The real client has never been captured; the HUD layout is a guess (`screen/layout.py` `live_guess`, provisional) |

A smell that ties these together: the tuned meta plan (`bloonsim/players/strategies/meta.json`) says eco sends
out-earn farms and farms only start at round 17; every human source says farm-first with 3-5 farms by round 13
(`research/strategy/build_orders.md`). Either the human meta is wrong or the sim's economy (farm payout, round
pacing, send eco) is off, and the economy is precisely the unverified layer. Tuning strategies against it now
bakes that in.

## 2. Where the logic is wrong or weak

### 2.1 Decision layer: undecided forks count as safe (the most important bug)

`bloonsim/decision/search.py:92` `_breaks` reads only `dead` and `lives_lost`. A fork that reaches its horizon
before the rush resolves is therefore "held", and in `kill_check` "not lethal". Horizons (`decision/config.py`):
`threat_sim_s = 15` after the last send spawned, `kill_sim_s = 30`. A red crosses Park (1046 px sent route,
`research/maps/_index.md`) in 15 s at 70 px/s; a BFB (17.5-21 px/s, `research/bloons.md`) needs 50-60 s, a
ZOMG 65-80 s. Consequence: BFB and ZOMG threats are systematically judged held, and blimp kills are never found by
search, only by the scripted schedule.

Fix: horizon derived from the slowest bloon's remaining path (plus children) rather than a constant, an explicit
"unresolved" verdict that escalates (longer fork or surrogate) instead of passing, and a stop condition "every rush
bloon and child gone".

### 2.2 Game-theoretic framing is one ply

- Threat check = maximin security (opponent spends its whole cash bound on one homogeneous rush; our only
  reaction is Tower Boost at first spawn, `analysis/_core.py:437-441`). Kill check = best response against a
  static board plus a 15 % lives margin.
- No checkpoint reasoning ("they bank through rounds 11-12 and hit 13"; `04` §4 promised it; `analysis/eco.py`
  `latest_safe_buy` and `max_cash_at` exist but are unused).
- No saving for our own kill (`kill_save_horizon_s = 0`), no reaction other than Tower Boost (no spikes, sells,
  targeting changes, mid-rush buys), no mixed rushes, no pressure sends, no priced eco pause.
- The 30 % lives tolerance is a hand-set gamble that replaced over-defence (v1: 3-7, "20-33 defence orders"); the
  right fix is P(rush) x cost(rush) vs insurance cost, which needs an opponent-type prior.
- The fork fires Tower Boost at first spawn while the scripted layer withholds the last boost until round 14
  (`meta.json:120`, `players/scripted.py:942-945`): "held with boost" in the search may not be held in the match.
- Two consecutive "acceptable" leaks compound (150 -> 105 -> 74) because tolerance is 30 % of *current* lives.

### 2.3 Privileged information and the opponent model

- `decision/player.py:278` `_kill_signature` reads the opponent's true lives from `self._match.state`;
  `decision/belief.py` keeps opponent lives and power trackers, while `match/config.py` `VisibilityConfig`
  declares `opponent_lives`, `opponent_power_state`, `opponent_send_queue` HIDDEN. One of them is wrong; the
  live bot inherits the assumption.
- `UnknownsConfig.network_latency_s` defaults to 0 and observations read the authoritative opponent field, not a
  lagging mirror. A policy tuned here over-trusts what it sees.
- `decision/opponent.py`: sends are debited only when they start spawning on our track; queued sends are both
  unpaid in the ledger and removed from the belief (`belief.py:51-57`), so the threat fork neither includes the real
  incoming rush nor its cost. Banks and village discounts are unmodelled (the "upper bound" is not one for bank
  users).
- `screen/estimator.py` `OpponentEconomy.eco()` / `refund()` are never called: live opponent bounds only widen.

### 2.4 C++ engine: design couples runtime to digest fidelity

- Projectiles carry a generic insertion-ordered dict of variant values (`cpp/full/fs.h` `Val`, `Dict priv`)
  purely so the export reproduces Python dict order for `state_digest`; stamp-ordered sparse dicts and
  linear-searched `Stats` exist for the same reason.
- Python objects live inside the C++ state (`fs.h` `PyObject*` in `Val`, loadouts, pending actions): the GIL is
  held for the whole `step`, clones touch refcounts, threads are impossible; parallelism must be processes.
- Any non-send action forces a full export, a Python tick and a re-import (`fast/rollout.py:170-191`). There are
  no native place/upgrade/sell/targeting/ability actions and no native stop conditions.
- Per-call allocations in `rows_in_range`, `find_target`, `do_multifire`, `process_bloons`; `Side::tower` is O(n).
- A stale or missing build silently falls back to Python with a warning: in training that is a silent 50x slowdown.
- Toolchain: Python 3.14 + numpy 2.5 unpinned; `tools/venv_run.py` hardcodes the 3.14 site-packages path; no
  pinned compiler; cross-platform bit identity untested (`std::atan2/sin/cos` in `fs_towers.cpp`).

float32 emulation itself is cheap and correct; it is not the bottleneck. Decision: keep float32 semantics exactly,
no fixed point, no SoA for towers/projectiles (counts are tens), no more work on the `_ccore` hot-loop kernels.

### 2.5 Live side is not started

Nothing has been run against the real client. Opponent economy tracking is unwired; the round timer is not read;
actuation `verify` blocks the 10 Hz estimator loop for up to 0.8 s (`screen/actuator.py:365-385`); click-to-screen
latency is never measured; the replay decoder has zero real dumps (`docs/ground_truth/REPLAY_FORMAT.md`).

### 2.6 Process risks

- `tests/conformance/golden_digests.json` regenerated in 16 commits over 8 days (5 on 10-17): the goldens detect
  little and can bake in a wrong conflict resolution from the criss-cross merges.
- 12 test files and 5 tools files hardcode `/Users/alex/...`: the "verified against the real game" suite is all
  skips on any other checkout.
- 64 worktrees, 66 branches, all merged into main except `seg-b` (a golden regen + a merge). `.claude/worktrees/`
  is not git-ignored.
- `scratch/` holds real harness code (`seg.py`, `seg_run.py`, `airpin.py`, `TOWER_AGENT_BRIEF.md`) next to junk.
- Stale docs: `CONFORMANCE.md` (G11 says Heli/Ace never attack; findings against `fdba044`), `WORK_BREAKDOWN.md`
  (wave-2 skeleton), `RUNBOOK.md` §4 ("abilities not derived" while `trace/inputs.py` derives them),
  `research/strategy/meta_loadouts.md` caveat 1 (calls ClassicRules the target; the target is Boosts Only).
- Test folders are named after branches (ws1..ws9, re_*, tv*, verify, trace_real), not behaviour.

### 2.7 libm (decided: no)

Timers, distances and tick boundaries are exact in float32 already. Double-rounded trig only moves projectile
headings at the 1e-4 level, noise next to unmodelled opponent latency. Reading libm would buy longer
divergence-free replay windows for the diff tool, not training value.

## 3. Roadmap

### Phase A: ground truth for the Battles layer (first)

Record v3 traces of every match type with the recorder (Tutorial/offline, Sandbox, Battles TV, private match vs
own second account, read-only). Include cash, income, lives, power trackers and round timers in the diff for every
non-Sandbox mode. Targets, in order: income timer carry; send cost and eco; queue head tick (G4); round-start rule
and host slot; boost ready tick (G2) and Tower Boost first active tick (G3); all three Boosts Only powers; camo and
regrow unlock offset; sent-MOAB half health; farm and bank payouts; Heli under the cursor (v3). Run the
farm-vs-eco question in Sandbox directly. Until this lands, strategy is not tuned.

### Phase B: decision fixes that need no engine work (parallel with A)

1. Fix §2.1 (horizon from bloon speed, unresolved verdict, "rush gone" stop).
2. Checkpoint threats: the opponent banks until calendar round r; reserve R(t) from `latest_safe_buy`.
3. Reactions: Red Hot Spikes, farm sells, targeting changes, mid-rush buys, consistent boost policy between fork
   and reflex layer.
4. Remove privileged reads; opponent lives/powers from the Observation only; lagging mirror and a latency
   distribution in the sim; queued sends kept (and paid) in the belief.
5. Stochastic evaluation (decision jitter, reaction delay, model noise, map and side stratification) with
   sequential tests (SPRT / Elo with confidence intervals). No more 10-game deterministic tables.

### Phase C: C++ speed-up, exact to the game

1. Freeze a semantics snapshot: branch pointer `semantics-v1` on main after the cleanup; the C++ engine targets
   it; the pointer moves only when a trace-verified engine change lands, and every engine commit is gated on
   `tests/fast`.
2. Per-tower native set instead of the global `NATIVE_TOWERS` flag; re-sync `fs_towers.cpp` once against the
   snapshot; port in order of bot usage (meta loadout towers, Farm and bank, Village, Bomb, the three powers);
   forbid unported towers in training loadouts rather than porting Heli, Chipper store, Engineer sentries and
   Cobra first.
3. Native actions (place, upgrade, sell, targeting, ability) with validation (map mask in `Data`), native stop
   conditions (lives drop, round reached, tick budget).
4. Separate runtime layout from export layout: typed projectile and status records, scratch buffers, dicts
   synthesized only on export. Target: 100k ticks/s on busy fields.
5. Processes with a forked, inherited data pack; training entry point fails hard on fallback and logs reasons.
6. Differential tests on bot-generated action streams; digest a 1 % sample of training matches.

### Phase D: training

1. Supervised hold-table surrogate (board features + rush -> lives lost, leak tick) from logged forks; full forks
   only near the margin.
2. Per-map opening and eco plans by search over the scripted plan's parameters under the adversarial rush finder
   as a hard constraint and permanent regression gate.
3. League in the style of policy-space response oracles over the scripted + search knobs: exploiters vs the
   champion, champion re-tuned vs a mixture of past exploiters, exploitability tracked, mixture sampled at match
   start; held-out maps and opponents.
4. Then a small RL policy on a factored action space (eco send, build step go/wait, rush go/hold/boost, Tower
   Boost, spikes) at ~1 s cadence with the scripted plan as behaviour prior; win reward plus a small annealed
   shaping term.
5. Replays, once one real dump parses: opening books, rush-timing distributions, opponent priors. Not imitation of
   the decision layer.

### Phase E: live play

`docs/io/LIVE_CALIBRATION.md` on the real client; asynchronous actuation with measured click-to-screen latency;
opponent send inference from their field's bloon composition; first inputs offline; then a private match.

### Hygiene (now)

Prune merged worktrees and branches; ignore `.claude/worktrees/`; resolve trace paths from the repo root; golden
regeneration as a reviewed commit with the real-trace tests as the correctness gate; promote harness scripts out of
`scratch/`; pin Python and numpy; mark stale docs historical; fix the ClassicRules mentions.
