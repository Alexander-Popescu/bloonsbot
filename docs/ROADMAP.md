# Roadmap (authoritative plan)

Status: 2026-10-17. Source: `docs/review/strategic_review_2.md` §3 (review 2, on main since `ca521bd`), plus the
user decisions in the [Decisions log](#decisions-log). This file replaces the plans in `docs/review/strategic_review.md`
§5.1, `docs/simulator/WORK_BREAKDOWN.md` and `docs/strategy/09_validation_and_milestones.md` (milestones) as the
order of work. Index of all docs: [`docs/README.md`](README.md). Feature requests: `docs/backlog/FEATURE_QUEUE.md`.

Scope: Steam Bloons TD Battles 1 v6.24, Assault, Boosts Only rules (Tower Boost, Bloon Boost, Red Hot Spikes),
competitive map rotation.

How to use this file:
- `[ ]` open, `[~]` in progress (say where), `[x]` done (give the commit). Tick an item only when its "done when"
  holds; if the criterion turns out wrong, change the criterion in the same commit and say why.
- Item ids (A3, B1, ...) are stable; refer to them in commit messages and other docs.
- **Gate:** strategy parameters (`bloonsim/players/strategies/meta.json`, scripted openings, decision-layer
  thresholds) are not tuned until A2-A10 are done. The economy is the unverified layer (review 2 §1: the tuned
  plan says eco out-earns farms until round 17, every human source says farm first).

---

## Hygiene (now)

Status: H1, H2, H3, H5, H6 done 2026-10-17 (merged to main; CI green: 1487 passed, 0 failed). Open: H4, H7, H8, H9.

- [x] **H1 Repository cleanup** (`afb22d7`..`9be7d5a`; 62 worktrees and 61 merged branches removed, `seg-b` reconciled and deleted; three old agent worktrees under `.claude/worktrees/` remain because one is locked by a live pid and two hold untracked files: user decision). Prune merged worktrees and branches (64 worktrees, 66
  branches; only `seg-b` unmerged), git-ignore `.claude/worktrees/`, promote the harness scripts in `scratch/`
  (`seg.py`, `seg_run.py`, `airpin.py`, `TOWER_AGENT_BRIEF.md`) to `tools/` and leave only junk to delete.
  Done when: `git worktree list` and `git branch` show only live work, `.claude/worktrees/` is ignored, and no test,
  tool or doc refers to a file under `scratch/`. Depends on: nothing.
- [x] **H2 Test paths, local CI script, pinned toolchain** (`fc727da`..`2669f25`: `tests/conftest.py` `trace_path`/`needs_trace`, `BLOONSIM_TRACES`, `BLOONSIM_REQUIRE_TRACES=1`; `tools/ci_local.py`; Python 3.14 + numpy 2.5.3 pinned; `tests/match/test_end_to_end.py` meta vs meta py == cpp_full digests). Resolve trace and game-data
  paths from the repo root (12 test files and 5 tools files hardcode `/Users/alex/...`); one local CI script that
  runs the suite including `tests/fast` and the real-trace tests; pin Python and numpy; `tools/venv_run.py` stops
  hardcoding the 3.14 site-packages path. Done when: no file under `tests/` or `tools/` contains an absolute user
  path, the CI script passes on a fresh worktree, and versions are pinned in a checked-in file. Depends on: nothing.
- [x] **H3 Decision-layer horizon fix and privileged-read removal** (`a5a354b`..`191373d`). Tracked as
  B1 and B4a (Phase B). Done when: B1 and B4a are ticked.
- [ ] **H4 Golden regeneration policy.** `tests/conformance/golden_digests.json` changes only in its own commit
  that names the engine change and shows the real-trace tests passing (it was regenerated in 16 commits over 8 days,
  5 on 10-17, partly inside merges). Done when: the rule is written in `docs/simulator/CONFORMANCE.md` and the H2 CI
  script runs the real-trace tests whenever the goldens differ from `main`. Depends on: H2.
- [x] **H5 Mark stale docs historical** (`251cec3`..`2ea2d09`, merged). Banners on `WORK_BREAKDOWN.md` and
  `strategic_review.md`; `CONFORMANCE.md` gaps refreshed; `RUNBOOK.md` §4 corrected; `docs/README.md` index.
  Done when: merged to main.
- [x] **H6 Fix the ClassicRules mentions** (`01d2e58`, merged). No doc calls ClassicRules the target or scope
  (facts labelled "ClassicRules; not our scope" stay). Done when: merged to main.
- [ ] **H7 Stale note in `bloonsim/trace/inputs.py`.** The final notes line of `derive_actions` (about line 422)
  still says ManualPassive aim points and ability tower targets are not derived; both are derived now (tv2-dartling,
  recaim, seg-a). Done when: the note lists only click collection, bank withdrawal, tower commands (aircraft flight
  modes) and targets of tower-less powers. Depends on: nothing.
- [ ] **H8 Rename test folders by behaviour** (`ws1`..`ws9`, `re_*`, `verify`, `trace_real` are branch names).
  Done when: folders are named after what they test and the CI script still passes. Depends on: H2. Low priority.
- [ ] **H9 Research speed numbers.** The verified engine moves a red at 47.25 px/s, not the 70 px/s that
  `research/maps/_index.md` ("red travel time = L / 70") and `research/bloons.md` §2 use (found while fixing B1:
  Park's 1046 px sent route takes a red 22 s, a BFB 87 s, a ZOMG 113 s). Done when: the research tables state the
  engine speed and its derivation (cite `engine/bloons.py` `bloon_speed`), and the travel-time columns are regenerated.
  Depends on: nothing.

## Phase A: ground truth for the Battles layer (first)

Status (2026-10-17, evening): started. Three Battles TV traces recorded (mine Arena, swamp Speed Bananza to round
34, park MOAB Pit to round 20) plus a Training trace. They showed that top-arena games use Arena + FreePowerups
rules with free power choice, a random-roll 4th tower (`LobbyRules.CanRollLottery`), Speed/Bananza variants and
the Monkey Farmer, so all of those are now in the sim: lottery tower (`ea45239`), Bananza/Speed economy keys
(`166291f`), A4 send arrival tick (`e07945b`), Farmer (`c6c523d`), and **all 65 usable powers + the two Mega
Boosts** (branches pw-tower/bloon/eco/sabotage/track, merged `6d07a41`; per-category evidence in
`docs/simulator/powers/*.md`). Spectator traces are mirrors: cash/income/global lock are network copies and round
flow comes from the host's messages (reseed 7 ticks late), so they verify combat and powers, not the economy; A2,
A5, A6 still need the private match.
Late 2026-10-17: the replays drove 17 engine fixes (all from the binary, each with a trace regression test:
`round.active` never clears outside Sandbox, farm upgrade rescale/re-spread, sender queue check = the sender's
mirror and no receiver cap, chain lightning skips underground bloons, homing First = max distance travelled,
regrow copies statuses via GetCopy and shortens the history when the regen timer is due in the pop tick, pop and
delete paths run status Remove, MOAB sends accept camo/regrow toggles at base price, visual status bits, placement
overlap = box-vs-circle with edge test, Distraction child copy, sacrifice removal timing, bank income weapon
cooldown, grid-order First/Last target scan) plus a spectator mode in the diff that replays every mirror input
(round messages, reseeds, lives, cash, upgrade RNGs, collections, empty-region removals, Heli cursors, late Track
powers, tracker-only opponent powers) and recorder v4 (aircraft recorded every tick with their movement target).
Stock diff (`--ignore player.cash --ignore player.income`): mine 25,273 frames to tick 12,637 (Heli fire gap: v4
recording needed), park 32,316 frames to 16,158 (a Dartling dart 4e-4 px off: aim-point derivation), swamp 5,945
frames to 2,973 (24 Helis on one field: v4 recording needed). Goldens regenerated once (`917d368`), `semantics-v1`
moved. Still open: Red Hot Spikes camo detection per the binary (goldens change; decide), Juggerlanche's
out-of-bounds shuffle slot (knob), Lightning Bolts first-bolt target, leak-path DeleteBloon Remove, Strong-mode
grid scan ties, Ninja Sabotage ability timer one-tick miss (swamp 11896).
Recording policy decided 2026-10-17: every match type is recorded with the read-only recorder. How to record and
what to compare per match type: `docs/ground_truth/RUNBOOK.md` "Phase A checklist".

- [ ] **A0 Diff covers the Battles layer.** Outside Sandbox the diff already compares `player.cash`, `income`,
  `income_mult`, `lives`, `income_timer`, `global_cd`, the power trackers (`elapsed`, `uses`), `round.round/active/
  window` and the sent queue (`trace/view.py` `canonical`; `diff.py` drops cash, income and powers only when the
  mode is Sandbox, `SANDBOX_IGNORE`). Missing: the round-start timers (recorded as `timer` records and exported by
  `trace/sim_export.py`, but not in `canonical`). Done when: `canonical` includes the round-start timers, a
  non-Sandbox sim-vs-sim test shows a planted cash, income-timer, power-tracker and round-timer error as the first
  divergence, and the diff prints which Battles-layer fields were compared. Depends on: H2.
- [ ] **A1 One trace per match type.** Tutorial/offline, Sandbox, Battles TV (spectating), private match vs own
  second account (`launch_traced.py --allow-private-match`, read-only). Done when: each has a trace that passes
  `--info` (frames for both slots, rounds increasing, `setup` record) and the RUNBOOK checklist row is filled in.
  Depends on: nothing (the user plays).
- [ ] **A2 Income timer carry** (ES §2.3). Done when: income payouts match tick-exact over at least 5 rounds in a
  Tutorial or private-match trace. Depends on: A0, A1.
- [ ] **A3 Send cost and eco.** Done when: cash and income after every send in a trace match, for at least 10
  distinct send types including camo and regrow variants. Depends on: A0, A1.
- [x] **A4 Queue head tick (G4).** (`e07945b`, goldens `02d7afa`, `semantics-v1` moved there; head ticks in its
  arrival tick, observed on Battles TV mirrors, A5 to confirm on an authoritative receiver.) Done when: the first
  spawn tick of a send into an empty queue matches (knob `gap:sent_head_first_tick` resolved and removed). Depends
  on: A3.
- [ ] **A5 Round-start rule and host slot** (ES#7, UNKNOWN 13). Done when: round starts match tick-exact for
  rounds 1-15 in a private match, with which client is host (slot 0) recorded for both accounts. Depends on: A0, A1
  (private match).
- [ ] **A6 Boost ready tick (G2) and Tower Boost first active tick (G3).** Done when: first-ready tick (900 vs 901)
  and the boosted-tick count (720 vs 721) are read from a trace and the sim matches; G2 and G3 closed in
  `CONFORMANCE.md`. Depends on: A0, A1 (a mode with powers).
- [ ] **A7 All three Boosts Only powers.** Tower Boost (scope, duration, cooldown), Bloon Boost (spawn window,
  children), Red Hot Spikes (placement, spread seed, persistence, ES#30). Done when: a trace that uses each power at
  least twice diffs clean through the power's effect window. Depends on: A6 (and a match type that allows the
  Boosts Only powers; find out which in A1).
- [ ] **A8 Camo and regrow unlock offset.** Done when: the first round each modifier is purchasable matches the
  sim (`BloonUnlockRoundOffset`). Depends on: A1.
- [ ] **A9 Sent-MOAB half health.** Done when: a sent MOAB before round 30 shows half top-layer health in the trace
  and children at full health, as the sim does (ES §8.3). Depends on: A1 (rounds 18+; Sandbox is enough for the
  health, a real match for the round rule).
- [ ] **A10 Farm and bank payouts.** Payout per shot, shot spread, bank deposits, interest at the next round start,
  cap. Done when: farm cash and bank balance diff clean over 5 rounds with a 2/x farm and a bank. Depends on: A0, A1.
- [ ] **A11 Heli under the cursor outside Sandbox.** `SetCursor` (v3 traces) verified in Sandbox; check it in a
  real match. Done when: a non-Sandbox trace with a FollowPlayer Heli diffs clean. Depends on: A1.
- [ ] **A12 Farm vs eco in Sandbox.** Measure farm income against eco-send income over rounds directly in the game.
  Done when: a table of cash per round for farm-first vs eco-first is in `docs/simulator/engine_semantics.md`
  "Verified" section and says which of `meta.json` and the human sources (`research/strategy/build_orders.md`) is
  right. Depends on: A1 (Sandbox).
- [ ] **A13 Record results.** Done when: each of A2-A12 has an entry in `engine_semantics.md` "Verified against real
  trace", the matching gaps and knobs in `CONFORMANCE.md` are closed or deleted, and the `semantics-v1` pointer (C1)
  is moved for every engine change they caused. Depends on: A2-A12.

## Phase B: decision fixes that need no engine work (parallel with A)

Status: B1 and B4a done 2026-10-17 (merged to main). Caveat on B1: an unresolved fork now fails instead of
escalating, which can over-defend on boards that slow blimps (glue, ice); escalation to a longer fork or the D1
surrogate is still open. Blimp forks are 3-6x longer than before; think latency not re-measured. Strategy docs corrected in the "Revision 2026-10-17" sections
of `docs/strategy/04`, `05`, `06`, `08`, `09`. `docs/decision/DESIGN.md` is the design of record for the code.

- [x] **B1 Horizon from bloon speed** (`a5a354b`, `c82bde5`, tests in `tests/decision/test_decision_horizon.py`;
  review 2 §2.1). `decision/search.py` `_breaks`
  reads only `dead` and `lives_lost`, so a fork that ends before the rush resolves counts as held (threat) or not
  lethal (kill); `threat_sim_s = 15` and `kill_sim_s = 30` are far below a BFB (50-60 s) or ZOMG (65-80 s) crossing.
  Fix: horizon from the slowest rush bloon's remaining path plus children, an explicit "unresolved" verdict that
  escalates (longer fork or surrogate) instead of passing, stop when every rush bloon and child is gone.
  Done when: tests show a BFB and a ZOMG rush that leaks after 15 s judged not held, a blimp kill found by the kill
  check, and no fork result is "held" while rush bloons are alive. Depends on: nothing.
- [ ] **B2 Checkpoint threats.** The opponent banks until calendar round r; the reserve R(t) comes from
  `analysis/eco.py` `latest_safe_buy` and `max_cash_at` (both unused today). Done when: the threat check reports held
  / not held per upcoming checkpoint, eco spending respects R(t), and a test with a banking scripted opponent no
  longer kills the bot at the checkpoint. Depends on: B1.
- [ ] **B3 Full reaction set and one boost policy.** Reactions in the fork: Red Hot Spikes, farm sells, targeting
  changes, mid-rush buys, besides Tower Boost (today the only one, `analysis/_core.py:437-441`). The fork and the
  scripted reflex layer use the same boost policy (the fork fires Tower Boost at first spawn, the scripted layer
  withholds the last boost until round 14: `meta.json:120`, `players/scripted.py:942-945`). Done when: the fork's
  reactions are exactly the ones the match player can execute at that moment, and a test shows the same held / not
  held in the fork and in the played match for a boost-dependent rush. Depends on: B1.
- [x] **B4a No privileged reads** (`c82bde5`, `e0f849e`: `opponent_lives` defaults to EXACT (verify in-game),
  opponent power trackers derived from observed activations, goldens regenerated for the config change only). `decision/player.py` `_kill_signature` reads the
  opponent's true lives from `self._match.state`; opponent lives and powers come from the Observation only.
  Reconcile `match/config.py` `VisibilityConfig` with what the real client shows (`FEATURE_QUEUE.md` §2: decide from
  the game, not by assumption). Done when: nothing under `bloonsim/decision/` reads match state outside the
  Observation, and a test with the opponent fields hidden runs. Depends on: nothing.
- [ ] **B4b Lagging mirror, latency, honest opponent ledger.** A latency distribution in the sim
  (`UnknownsConfig.network_latency_s` defaults to 0; observations read the authoritative opponent field, not a
  lagging mirror); queued opponent sends kept and paid in the belief (today they are unpaid and removed,
  `decision/belief.py:51-57`); banks and village discounts in the opponent cash upper bound. Done when: the sim's
  observation of the opponent field lags by a sampled latency, the belief's cash bound is a true upper bound in a
  test with a bank user, and the threat fork includes queued sends. Depends on: B4a; latency values from A5
  (private-match traces).
- [ ] **B5 Stochastic evaluation with sequential tests.** Decision jitter, reaction delay, model noise, map and side
  stratification; SPRT or Elo with confidence intervals. Deterministic 10-game tables (5 maps x 2 sides, zero
  variance) are not evidence. Done when: one evaluation command reports Elo +- 95 % CI per map and side, stops by
  SPRT, and the tables in `docs/decision/DESIGN.md` §5 are replaced by its output. Depends on: nothing (C5 makes it
  cheaper).
- [ ] **B6 Priced insurance instead of a lives tolerance.** Replace the 30 % lives tolerance (a hand-set gamble that
  compounds: 150 -> 105 -> 74) by P(rush) x cost(rush) vs the cost of insurance, with an opponent-type prior
  (hand-set first, from replays later, D5). Done when: the threat decision uses the priced rule, two consecutive
  leaks cannot both pass as acceptable without the prior saying so, and B5 shows no Elo loss against the current
  rule. Depends on: B1, B3, B5.

## Phase C: C++ speed-up, exact to the game

Status: not started on the 2026-10-17 semantics. `bloonsim/fast/bridge.py` has `NATIVE_TOWERS = False` on main, so
every state with a tower runs the Python tick; stage 2a (five towers at low tiers) predates the trace fixes. Details
and measurements: `docs/simulator/PERFORMANCE.md` "Plan (2026-10-17)". Decided: exact to the game; the Python
engine is the spec; no libm work; float32 semantics kept exactly, no fixed point, no SoA, no more `_ccore` hot-loop
kernels.

- [~] **C1 Freeze a semantics snapshot.** Branch pointer `semantics-v1` created on main 2026-10-17 (after the H1-H3
  merges; the engine code is identical to the verify2 merge `36e50b4`); the C++ engine targets it; the pointer moves
  only when a trace-verified engine change lands; every engine commit is gated on `tests/fast`.
  Done when: the rule is in `PERFORMANCE.md` and the H2 CI script runs `tests/fast` against the snapshot. Depends
  on: H1, H2.
- [ ] **C2 Per-tower native set.** Replace the global `NATIVE_TOWERS` flag with a per-tower (type, upgrade path)
  set; re-sync `fs_towers.cpp` once against the snapshot; port in order of bot usage (meta loadout towers, Farm and
  bank, Village, Bomb, the three powers); training loadouts may not use unported towers (instead of porting Heli,
  Chipper store, Engineer sentries and Cobra first). Done when: each ported tower is digest-equal to Python on the
  snapshot in `tests/fast`, and the training entry point rejects a loadout with an unported tower. Depends on: C1.
- [ ] **C3 Native actions and stop conditions.** Place, upgrade, sell, targeting, ability, with validation (map mask
  in `Data`); stop conditions: lives drop, round reached, tick budget. Done when: a fork with these actions never
  exports to Python (`fast/rollout.py:170-191` path unused) and is digest-equal to Python. Depends on: C2.
- [ ] **C4 Runtime layout separate from export layout.** Typed projectile and status records, scratch buffers,
  dicts synthesized only on export; no `PyObject*` in the live state (`fs.h` `Val`, loadouts, pending actions), so
  `step` can release the GIL. Done when: 100k ticks/s on a busy field (bench zoo with meta loadouts) and digests
  unchanged. Depends on: C2.
- [ ] **C5 Process parallelism, no silent fallback.** Worker processes with a forked, inherited data pack; the
  training entry point fails hard when a state falls back to Python and logs the reason. Done when: N workers scale
  near-linearly on this machine and a planted unsupported state aborts training with its reason. Depends on: C3.
- [ ] **C6 Differential tests on bot-generated streams.** Done when: `tests/fast` replays action streams produced by
  the scripted and search players, and training digests a 1 % sample of matches against Python. Depends on: C3.
- [ ] **C7 Pinned C++ toolchain.** Compiler version pinned and recorded in the build; this machine is the reference
  platform (cross-platform bit identity of `std::atan2/sin/cos` is not a goal, libm is decided out). Done when: the
  build refuses an unpinned compiler or prints the mismatch, and `PERFORMANCE.md` names the reference platform.
  Depends on: H2.

## Phase D: training

Status: not started. Depends on A (economy verified), B1-B5 and C5.

**Training runner (C5, `bloonsim/match/pool.py`).** Training entry points run matches through
`run_matches(jobs, workers)`: `MatchJob` = a `MatchConfig` (own seed, `max_round`) plus two `PlayerSpec`s (scripted
strategy or a `"module:function"` player factory) or a recorded action stream; outcomes come back in job order and
do not depend on the worker count. It refuses up front what `fast.training_check` refuses, runs every match strict on
the C++ engine and raises `PoolError` (kind, job, tick, reason) on any Python tick, worker crash or failed check;
`check_fraction=0.01` re-runs 1 % of the matches on Python and compares digests (the C6 sample);
`MatchOutcome.state_hash` is the cheap native hash for sampling. `tools/train_smoke.py` measures matches/s; numbers,
limits (Python observations dominate a scripted match; Tower Boost and some meta tiers are not native yet) and the
GIL findings: `docs/simulator/PERFORMANCE.md` §10.10.

- [ ] **D1 Supervised hold-table surrogate.** Board features + rush -> lives lost and leak tick, trained on logged
  forks; full forks only near the margin. Done when: the surrogate's error on held-out forks is measured, the
  decision layer calls it with a calibrated margin, and B5 shows no Elo loss at a measured speed-up. Depends on: B1
  (correct labels), C3-C5.
- [~] **D2 Planner: per-map eco/build lines found by search against the opponent's best response** (branch
  `dec-plan`: `decision/lines.py`, `decision/planner.py`, `docs/decision/DESIGN.md` §7). Reframed 2026-10-18: no
  scripted play between threats. The bot kills when an affordable rush kills (kill finder), holds when the opponent
  can break the board now or at a checkpoint (vulnerability finder, checkpoint reserve), and otherwise plays a
  **line** (eco windows and reserves, build steps with round/cash triggers and book slots, boost policy) found per
  map by local search; `meta` is the search's initial point (`lines.line_from_config`), not the policy. A line is
  scored by its worst case: banked-cash adversary forks at every calendar checkpoint (hard constraint), then eco
  advantage at rounds 13/22/30 vs meta and an eco-greedy opponent, then win rate (incl. the mirror); all on the
  strict C++ engine through a process pool. In the match, `SearchConfig.planner` plays the stored line and re-plans
  its next steps when a threat check fails. Done so far: line format + converter (meta reproduces the scripted
  player's actions), evaluation, search (first three steps + eco cadence on park and the_rift, then all steps),
  stored lines in `decision/plans/`, `python -m bloonsim.decision.planner gate` (regression: no checkpoint that the
  recorded evaluation held may break). Done when: each competitive map has a stored line with no broken checkpoint
  (`gate --strict` passes) and the gate runs in CI. Caveat: the ROADMAP gate on tuning still applies, the economy
  (A2-A10) is unverified, so stored lines are provisional and must be re-searched after A2-A10. Depends on:
  A2-A10 (for final lines), B1-B3, C5; the kill / vulnerability / checkpoint agents for the in-match loop.
- [ ] **D3 League (policy-space response oracles).** Over the scripted + search knobs: exploiters vs the champion,
  the champion re-tuned against a mixture of past exploiters, exploitability tracked, the mixture sampled at match
  start; held-out maps and opponents. Done when: exploitability is reported per generation with CIs (B5) and falls
  over generations on held-out maps. Depends on: D2, B5.
- [ ] **D4 Small RL policy.** Factored action space (eco send, build step go/wait, rush go/hold/boost, Tower Boost,
  spikes) at about 1 s cadence, the scripted plan as behaviour prior, win reward plus a small annealed shaping term.
  Done when: it beats the D3 champion mixture with a significant Elo gain (B5) on held-out maps. Depends on: D3, C5.
- [ ] **D5 Replays as data.** Once one real dump parses (`docs/ground_truth/RUNBOOK.md` §8): opening books,
  rush-timing distributions, opponent priors (feeds B6). Not imitation of the decision layer. Done when: the dataset
  builder produces these three outputs from real dumps. Depends on: a parsed real replay dump.

## Phase E: live play

Status: not started; nothing has run against the real client. Perception numbers so far are from synthetic frames.

- [ ] **E1 Live calibration on the real client.** Run `docs/io/LIVE_CALIBRATION.md` steps 1-6 (read-only) and
  replace the provisional HUD layout (`screen/layout.py` `live_guess`); read the round timer. Done when: perception
  accuracy is measured on recorded real frames and the layout is no longer provisional. Depends on: nothing.
- [ ] **E2 Asynchronous actuation with measured latency.** `screen/actuator.py` `verify` no longer blocks the 10 Hz
  estimator loop (up to 0.8 s today, lines 365-385); click-to-screen latency measured. Done when: the estimator keeps
  10 Hz during actuation and the latency distribution is recorded. Depends on: E1.
- [ ] **E3 Opponent economy live.** Opponent send inference from their field's bloon composition; wire
  `screen/estimator.py` `OpponentEconomy.eco()` and `refund()` (never called today, so bounds only widen). Done when:
  on a recorded real match the opponent cash bound contains the true value (from the trace) at every income tick.
  Depends on: E1, A3, B4b.
- [ ] **E4 First inputs offline.** Tutorial / solo, never online first (`LIVE_CALIBRATION.md` step 7). Done when: the
  bot completes an offline match with every action verified by perception. Depends on: E2.
- [ ] **E5 Private match vs own second account.** Done when: a full private match is played and recorded (A1
  tooling) and the trace is diffed against the bot's own predictions. Depends on: E3, E4, B4a.

---

## Decisions log

Settled decisions only; reopen one only with the user. Dates are when the user decided.

| Date | Decision | Source |
|---|---|---|
| 2026-10-09 | Target: Steam Bloons TD Battles 1 (multiplatform build), v6.24. Data from the Steam install; wiki secondary. | user |
| 2026-10-09 | Mode: Assault only, Boosts Only rules (forced Tower Boost, Bloon Boost, Red Hot Spikes; PowerGlobalCooldown 0). Changed the same day from ClassicRules; ClassicRules facts are "not our scope". | user; review 1 §5.4 item 4 |
| 2026-10-09 | Maps: the competitive rotation only. All tier-4 upgrades unlocked. | user |
| 2026-10-13 | Ground truth: lldb and an injected read-only dylib recorder on the local game copy; never in competitive online play; no paid-content unlocks. Sandbox used through the account's own Club access. | review 1 §5.4 items 1-2 |
| 2026-10-13 | Fast engine: C++ under the Python API (hot loops, then the full-tick engine); the Python engine stays the reference; differential tests. Not a decompiler-assisted port. | review 1 §5.4 item 3 |
| 2026-10-13 | No week on a headless real-engine harness. | review 1 §5.4 item 5 |
| 2026-10-13 | Replays: passively capture Battles TV replays the client already downloads, local only (`replayDumps/`, git-ignored). | review 1 §5.4 item 6 |
| 2026-10-17 | Priority: simulation accuracy against real traces first, then C++ speed-up for training, then openings and bot logic. | user |
| 2026-10-17 | Private matches vs the user's own second account may be recorded (read-only recorder). Every match type (Tutorial/offline, Sandbox, Battles TV, private) is checked with the recorder. | user, after review 2 |
| 2026-10-17 | No libm effort: double-rounded trig stays. | user, after review 2 |
| 2026-10-17 | The C++ engine must be exact to the game. The Python engine stays the spec, verified by real traces; the C++ engine targets a frozen semantics snapshot (branch pointer `semantics-v1`) that moves only when a trace-verified engine change lands. | user, after review 2 |
| 2026-10-17 | Scope restated: Steam BTD Battles 1 v6.24, Assault, Boosts Only (not ClassicRules), competitive map rotation. | user, after review 2 |
| 2026-10-17 | Docs are local markdown files in the repo only (no cloud docs). This file is the authoritative plan. | user |
