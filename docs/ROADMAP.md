# Roadmap

**Vision.** The bot wins real Battle Arena matches on the owner's Steam account (Bloons TD Battles 1 v6.24,
Battle Arena ladder, normal rules). The only metric is real match results.

**The loop.** One real match (the owner gives the go for each match). Its logs and memory trace land in
`game_data/live_sessions/<id>/`. `tools/match_reading.py` reads them and classifies the loss (perception,
actuation, verdict or strategy) and names the first fix. A subagent makes that one fix, code and tests only. Merge,
next match. The sim is the in-match decision engine and the place to reproduce a lost real game at 100x speed; it
is not a gate and not a yardstick.

## Milestones

| # | Milestone | Done when | Status |
|---|-----------|-----------|--------|
| 1 | Every action kind lands in a real match | placements, upgrades and sends verified in memory; actuation ok rate above 90 % | done 2026-11-04 (match 4: a full match through the memory UI path) |
| 2 | First win at Yellow Stadium | one real win | done 2026-11-04 (match 5, ying_yang, round 21); second win match 7 (park, round 19) |
| 3 | Positive record at Yellow Stadium | more than 5 wins in 10 consecutive matches | open |
| 4 | Climb | the same record in the next arena, repeated to the top | open |

## Matches

| # | Date | Arena | Result | Class | Fix |
|---|------|-------|--------|-------|-----|
| 1 | 2026-11-02 | Yellow Stadium | loss, round 3 | actuation: rules popup never closed, lobby picks during the intro animation, send panel unmeasured | picks wait for the picker; popups closed; send panel layout |
| 2 | 2026-11-03 | Yellow Stadium | loss, round 16 | actuation: selected tower ate clicks, serial executor, no banana collection | deselect after placement, detached verification, collection |
| 3 | 2026-11-03 | Yellow Stadium | loss, round 4 | actuation: right-side field mapping, wrong lobby card | enactment rebuilt on the game's UI tree read from memory |
| 4 | 2026-11-04 | Yellow Stadium | loss, round 25 | decision: farm sold early, sends refused as locked, natural round unevaluated | sell gate, send-page turning, always-on survival scan |
| 5 | 2026-11-04 | Yellow Stadium | WIN, round 21 | overlay off, ghost read at the shop card, early boost, farm policy | overlay on, ghost at the spot, boost before the MOAB, pro farm policy |
| 6 | 2026-11-05 | Yellow Stadium | loss, round 18 | decision: false kills vs his easy defence, no answer to his MOAB, Ace in a corner | decision overhaul T0-T11 (positions, kill truth, pro-response defender, lattice width, burst execution, scan table, threat reserve, farm policy, aircraft coverage, powers, targeting, reading verdicts) |
| 7 | 2026-11-05 | Yellow Stadium | WIN, round 19 | kill bursts cancelled by the slip rule, farm at round 11 | slip allowance per input, eco floor stands down for the farm step, overlay strip beside the game |
| 8 | 2026-11-05 | Yellow Stadium | loss, round 5 | scan fix dropped as stale, Sub left Submerged, cheapest-upgrade choice | survival orders never stale, scan depth stage, targeting re-evaluated after an upgrade |
| 9 | 2026-11-05 | Yellow Stadium | loss, round 34 | strategy: $19k of defence vs an opponent who never rushed, farm at round 11, $27k of ZOMG orders that took 0 lives, death to a MOAB with $7.7k | economy first (leak tolerance by round, farm reserve, tier 4s), threat reserves instead of buys, eco-stream reactions, send-time kill re-check, speculation layer |
| 10 | 2026-11-05 | Yellow Stadium | loss, round 23 | strategy: $26k of defence vs a 4-tower opponent, farms never upgraded, 39 % of bananas lost, no sale, death to a MOAB with $4.2k | no pre-emptive buys, farms-first rung, sell to defend, scan-gated reactions, immediate collection, executor lanes, lethal thinks always buy |
| 11 | 2026-11-05 | Yellow Stadium | WIN, round 17 (147 vs 0) | early game: farm waited for a standing defence, rules popup up all round 1, farm 2-0 starved by eco until round 8, kill two rounds late (cash spent during the think), $1,650 of reactions to a natural leak, collects failed on false verdicts, purchases dropped stale behind send chains, speculation 0 hits | farm #1 on the scan's verdict, popup closed at match start, farm tiers reserved from eco, kill hold from think launch, natural leaks targeting-only, collect verdicts fixed, purchases ahead of sends, speculation re-keyed, observed-opponent profile |
| 12 | 2026-11-05 | Yellow Stadium | WIN, round 19 | Ace before the farm (the pool line opens with the Ace, the farm rung reserved nothing), $13,750 of defence, no kill at his 3 lives (counter-rush race starved by the kill scan), camo rush answered with the wrong tiers | farm #1 before the line's defence steps, kill finisher + gate line, kill scan priority level with the survive check, camo/lead-filtered reactions |
| 13 | 2026-11-05 | Ceramic Crucible | WIN, round 28 | kill-think hold froze idle cash r12-r26 ($3.4k -> $32k idle, three 2-0 farms vs his nine 2-4s), no farm investment | kill hold as a reserve, the economy planner (simulated farm futures, per-side economy rate) |
| 14 | 2026-11-05 | Ceramic Crucible | loss, round 25 | four BFBs ($10k) each taken down by a placed Buccaneer 0-4 harpoon + resale (defender model had no ability/resale), 19 Zebras 0 lives (engine fidelity), his 3 BFBs: the scan's window ended before a BFB crosses, no farm sale on a lethal forecast, $3.6k of "still dies" buys | takedown defender set, forecast to the field's end, sells before "still dies", MOAB eco penalty + no re-send, boost after the send timed to the spawn, planner wait moves bought |
| 15 | 2026-11-05 | Ceramic Crucible | loss, round 30 ($25.5k unspent) | nobody rushed us after r23; the scan called the natural rounds 26-29 "dead" (0 real lives lost: the imported Ace plane flew from the path start) so every rung stood down and the natural r30 killed us; his Banks + farm sell-and-rebuy cycle (income 5,536 vs 1,053); a robust $9k ZOMG never sent (dropped order counted as sent, in-flight gate) | imported aircraft keep their flight state; dead forecasts distrusted against real losses; high-cash lethal table; kill order counts from its first confirmed send, resend through a think in flight, late thinks cancelled; planner Banks + sell-to-fund + farm count from his + withdrawals |
| 16 | 2026-11-05 | Ceramic Crucible (riverside) | abandoned r19 (147 vs 73; the bot disarmed on a false game-over flag, the owner finished by hand) | farm still not first (a stale planner "hold" let the Ace line step open; a threat reserve converted to a Chipper on a $75 send), the first Tower Boost on a holding field, eco / farms / kills frozen in reaction windows while the scan held (his income 1,240 vs our 430 at r20 on three 2-4 Banks), the Bank move dropped as "dies" by a fork that buys no defence, over1 pulses ended the run | farm #1 wanted = every non-farm purchase waits unless a trusted lethal; powers priced against the round's tolerance after purchases; responding / danger hold only when the scan fails; eco-only moves valued when the hold fork survives, full Banks cashed out; a real end needs over2 or lives 0 held 0.5 s |
| 17 | 2026-11-05 | Ceramic Crucible (cards) | WIN, round 21 (52 vs 0) | owner: rushes that would have killed him earlier were not sent, farming "pretty bad but not awful", first placements short-sighted, boosts used early again | two true kills unsent (r6 $870 "fragile" to his Tower Boost alone; r17 $792 robust, dropped by the send-time re-check then held by a threat reserve); farm 1-0 for nine rounds (the line's Chipper / Ace took the tier's cash while the planner was not live); the pro spots discarded on the left side (generic coverage spots, three camo-blind Bombs); two boosts spent where a free targeting change held | a current robust think overrules the re-check, a reserve-only need no longer blocks the resend; the line waits for the farm tier the planner wants; pro spots mirrored to our side (route-relative); a free hold beats a power in the scan's pick |
| 18 | 2026-11-05 | Ceramic Crucible (wattle_resorts) | WIN, round 16 (29 vs 0) | the match-16/17 fixes held live; 144 lives lost r5-r8 after a scan need was dropped on one holding frame inside his rush; the r9 kill order starved by defence purchases (4 of 11 sends, then a dribble); farm #3 bought on a lethal scan; a second farm sold for an upgrade the sales could not reach; the first true kill (r13 $1,540) called fragile by three sets | a scan need stays a reserve while his rush event is open; a starved kill order is cancelled whole; the farm rung yields on a lethal scan; sales only when they reach the purchase; a rush fragile only to his remaining powers is sent as bait within the pro rush cost |
| 19 | 2026-11-05 | MOAB Pit (cards) | loss, round 12 (0 vs 120) | owner: "no reason you should be losing to this kind of stuff; you use too many towers, focus on upgrades more; keep your banana farms closer together" | lost in r7 (129 -> 39 lives to 39 Greens with $434-$690 in hand): a farm tier bought under a failing scan, the scan's pick took a sell-and-new-tower over an equal upgrade (twice sold and rebought the Ace in r2), an affordable fix held 145 ticks on a dead forecast; 14 placements / 4 sales (a reaction's placement never bound the line's step, so the line placed a third Chipper and a third Ace); farms 151-240 px apart on track spots (the farm asked for the coverage policy) | farm tiers and policy farms wait under a failing scan; upgrades and targeting rank before new towers before sales at equal lives, never sell-X-to-place-X; an affordable fix is due now on a failing scan; an open line step binds an own tower of its type; eco towers use the farm cluster policy |

Per-match detail and analyses: `game_data/live_sessions/<id>/reading.md` and `analysis.md`, never here.

## Parked

Human timing layer; the overlay beyond the current read-only one; E5 private match; sim-side yardsticks (paired
runs, D9 score, proline fidelity) unless a real loss asks for one.

## Rules

This page is rewritten at milestones, never appended per run. Fix agents touch code and tests only, never the
project-wide docs. Agent rules and compute budget: `docs/AGENT_RULES.md`. Index of all docs: `docs/README.md`.
Feature requests: `docs/backlog/FEATURE_QUEUE.md`.

The sections below are the detailed backlog and the history of the project's phases; the plan above is the order of
work.

## Goal (user, 2026-10-18)

Better than any human at BTD Battles 1. "No scripted play. The bot should constantly take the current enemy board
position and resources available and determine if any rushes would knock them out (with powers, etc.), and check
other things like your own vulnerabilities. This should be passively done constantly as an instant-win condition,
along with optimal play."

What follows from it (agreed 2026-10-18):
- **The kill check and the vulnerability check run all the time**, on every decision tick, not on a schedule and not
  only when a script says "rush now". A found kill is played at once; a found hole is closed (or the line that leaves
  it open is dropped) before the opponent can afford it.
- **Scripted strategies are a prior, not the player.** The `meta` plan (`bloonsim/players/strategies/meta.json`,
  `players/scripted.py`) is the starting point of the searched eco/build line and a smoke-test opponent. It is not
  tuned and it does not decide.
- **The yardstick is best response, not mirrors.** Win rates against scripted mirrors say almost nothing (the
  2026-10-16 tables in `docs/decision/DESIGN.md` §5 are deterministic, zero-variance outcomes). Strength is measured
  against best-response and exploiter opponents on the exact engine, and against real human play (replays).
- **Real-time reaction is a live-play problem.** On the exact C++ engine a fork costs a clone (12 µs median,
  `PERFORMANCE.md` §10.9, branch `cpp-perf`) plus its horizon at the board's speed. A 30 s fork (1,800 ticks at
  60 ticks/s) is about 6 ms per core on a round-5 board, 18 ms at round 20 and 25-40 ms at round 30 (fork + rollout
  45k-71k ticks/s there); blimp forks are 3-4x longer (a ZOMG crosses Park's sent route in 101 s; its fork horizon
  tail is 113 s). On the 16-core machine that is
  roughly 40-250 forks per 0.1 s decision: enough for a cheapest-first kill and vulnerability check with early stops
  and caching, and C4/C9 and one-field forks widen it. The search keeps up; seeing the board and clicking with a
  known, short latency is the hard part (Phase E).

How to use this file:
- `[ ]` open, `[~]` in progress (say where), `[x]` done (give the commit). Tick an item only when its "done when"
  holds; if the criterion turns out wrong, change the criterion in the same commit and say why.
- Item ids (A3, B1, ...) are stable; refer to them in commit messages and other docs. An item whose meaning changed
  says so; a retired id is listed as retired and never reused.
- **Gate:** results that depend on the economy (the searched lines of B10, the reserve schedule of B2, the income
  model of B4b) run on the Python spec's economy until A2-A10 are done, and are re-checked when they land. The
  economy is the unverified layer (review 2 §1: the old tuned plan says eco out-earns farms until round 17, every
  human source says farm first). No scripted parameter is tuned at all.
- **Documentation diet (review 2026-11-01 §7.10):** from 2026-11-01 an item's status is one line (state, date,
  commit, link to the result file), not a dated paragraph per branch; the accreted status history below moves to
  `docs/archive/ROADMAP_HISTORY.md` (hygiene H9, not yet done); results files keep the header, the overall line,
  the per-map table and the Reading, never the full exploitability dump or 300-row tables; `docs/decision/DESIGN.md`
  is frozen except its "Design of record" section.

---

## Hygiene (now)

Status: H1, H2, H3, H5, H6 done 2026-10-17 (merged to main; CI green: 1487 passed, 0 failed); H4, H7, H9 done
2026-10-21 (branch `hygiene-h479`). Open: H8 (low priority). Follow-up: a few tests still hardcode a Red speed of 73.5
(`tests/conformance/test_engine_bloons.py` pending, `test_model_ticks.py`, `tests/ws2/test_bloons.py`).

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
- [x] **H4 Golden regeneration policy.** (`32db2f4`, 2026-10-21: the rule and the `semantics-v1` practice in
  `docs/simulator/CONFORMANCE.md` "Golden regeneration policy"; `tools/ci_local.py` runs `tests/trace_real` with slow
  tests and `BLOONSIM_REQUIRE_TRACES=1` whenever the goldens differ from `main`, `--golden-gate`;
  `tests/ci/test_ci_local_golden_gate.py`.) `tests/conformance/golden_digests.json` changes only in its own commit
  that names the engine change and shows the real-trace tests passing (it was regenerated in 16 commits over 8 days,
  5 on 10-17, partly inside merges). Done when: the rule is written in `docs/simulator/CONFORMANCE.md` and the H2 CI
  script runs the real-trace tests whenever the goldens differ from `main`. Depends on: H2.
- [x] **H5 Mark stale docs historical** (`251cec3`..`2ea2d09`, merged). Banners on `WORK_BREAKDOWN.md` and
  `strategic_review.md`; `CONFORMANCE.md` gaps refreshed; `RUNBOOK.md` §4 corrected; `docs/README.md` index.
  Done when: merged to main.
- [x] **H6 Fix the ClassicRules mentions** (`01d2e58`, merged). No doc calls ClassicRules the target or scope
  (facts labelled "ClassicRules; not our scope" stay). Done when: merged to main.
- [x] **H7 Stale note in `bloonsim/trace/inputs.py`.** (`8ee20e3`, 2026-10-21: the notes line and the docstring list
  only click collection on an authoritative field, bank withdrawal before v5, tower commands beyond the v4 aircraft
  state, targets of powers that place no power tower.) The final notes line of `derive_actions` (about line 602)
  still says ManualPassive aim points and ability tower targets are not derived; both are derived now (tv2-dartling,
  recaim, seg-a). Done when: the note lists only click collection, bank withdrawal, tower commands (aircraft flight
  modes) and targets of tower-less powers. Depends on: nothing.
- [ ] **H8 Rename test folders by behaviour** (`ws1`..`ws9`, `re_*`, `verify`, `trace_real` are branch names).
  **Retired 2026-11-01** (review §5: no bearing on the goal; the id is not reused).
- [ ] **H9 Roadmap history to an archive** (review 2026-11-01 §7.10). Move every dated status paragraph of this
  file to `docs/archive/ROADMAP_HISTORY.md` and leave one status line per item. Done when: this file is under 400
  lines and every item has one status line.
- [ ] **H10 Training docs to an archive** (review 2026-11-01 §7.8). Move `docs/training/LEAGUE.md`, `MIXTURE.md`,
  `DISTIL.md`, `MACRO.md`, `VALUE.md`, `OPTYPE.md` to `docs/training/archive/` with a one-line pointer each; the
  code stays. Done when: `docs/README.md` lists them under archive.
  Done when: folders are named after what they test and the CI script still passes. Depends on: H2. Low priority.
- [x] **H9 Research speed numbers.** (`9833556`, 2026-10-21: speed = f32(45 x (SpeedMultiplier + 0.05)) with BaseSpeed
  70 x f32(9/14) and `speed_modifier` 0.05; 272 route rows of `research/maps/*.md`, `_index.md`, `research/bloons.md`
  §2, `research/rounds.md` and both generators regenerated. Correction: Park's 1046 px sent route takes a Red 22.1 s,
  a BFB 77.5 s, a ZOMG 101.1 s; the 87 s / 113 s quoted before were the fork horizon tails, x 1.1 + 2 s.) The verified
  engine moves a red at 47.25 px/s, not the 70 px/s that
  `research/maps/_index.md` ("red travel time = L / 70") and `research/bloons.md` §2 used. Done when: the research tables state the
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
moved.
2026-10-18: Red Hot Spikes camo applied (the piles hit camo bloons per the binary, `CWeapon::Fire`; merge `a21011e`,
goldens regenerated, `semantics-v1` moved; audit item E1, recording R1 confirms). The C++ porters' oddities and the
trace rounds' open items were audited in `docs/review/python_reference_audit_2026-10-18.md`: still unverifiable or
probably wrong and waiting for a recording or trace test are Lightning Bolts first-bolt target (E2, R5), Ninja
Sabotage timer one-tick miss (E3, T3), Strong-mode grid scan ties (E5, T5), Juggerlanche out-of-range shuffle slot
(E6, R6), Dart placement on park track pixels (E7, R7), an expiring sentry's last weapon pass (N1, R2), sentry on
Engineer sale (item 11, R3), lifetime while disabled (N2, R4), Heli pursuit of a regrown bloon (item 1, R8) and the
draw sort at 24+ towers (N3, T8). See A14.
Recording policy decided 2026-10-17: every match type is recorded with the read-only recorder. How to record and
what to compare per match type: `docs/ground_truth/RUNBOOK.md` "Phase A checklist".

- [x] **A0 Diff covers the Battles layer.** (`a09cebd`, timer list `2daeb01`: `canonical` has a `timers` section,
  compared outside Sandbox / spectating traces; `tests/trace/test_diff_battles_layer.py` plants cash, income-timer,
  tracker, round-timer, sent-wave and round errors; every report prints `battles layer compared: ...`; slot-qualified
  `--ignore s1:...`; the sim runs `UnknownsConfig.round_timer_list = "game"`, the default since branch `sim-a0-cpp`,
  which ported it to `fs_round.cpp` (native, `tests/fast` digest-equal; goldens unchanged, no 600-tick sample falls
  where the lists differ; `semantics-v1` moved to `450b757` for it and to `286bc6f` with the session S fixes; `"legacy"` stays selectable on the Python fallback); first real
  evidence `tests/trace_real/test_training_park_economy.py`.) Outside Sandbox the diff already compares `player.cash`, `income`,
  `income_mult`, `lives`, `income_timer`, `global_cd`, the power trackers (`elapsed`, `uses`), `round.round/active/
  window` and the sent queue (`trace/view.py` `canonical`; `diff.py` drops cash, income and powers only when the
  mode is Sandbox, `SANDBOX_IGNORE`). Missing: the round-start timers (recorded as `timer` records and exported by
  `trace/sim_export.py`, but not in `canonical`). Done when: `canonical` includes the round-start timers, a
  non-Sandbox sim-vs-sim test shows a planted cash, income-timer, power-tracker and round-timer error as the first
  divergence, and the diff prints which Battles-layer fields were compared. Depends on: H2.
- [x] **A1 One trace per match type.** Tutorial/offline, Sandbox, Battles TV (spectating), private match vs own
  second account (`launch_traced.py --allow-private-match`, read-only). Done when: each has a trace that passes
  `--info` (frames for both slots, rounds increasing, `setup` record) and the RUNBOOK checklist row is filled in.
  Depends on: nothing (the user plays). Status 2026-10-21 (branch `sim-p-audit`): **the private row is filled**
  (session P, `private_wattle_P1` = `validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace`, recorder v5,
  a live online private match recorded as the guest; RUNBOOK §9). Caveat: the lobby ran ClassicRules + Private, not
  Boosts Only, and the host-slot swap (P2) was not played.
- [x] **A2 Income timer carry** (ES §2.3). Done when: income payouts match tick-exact over at least 5 rounds in a
  Tutorial or private-match trace. Depends on: A0, A1. Status 2026-10-21 (branch `sim-p-audit`): **done** on the
  authoritative client of session P: 49 payouts every 360 frames over 17 rounds, `income_timer`, cash and income
  exact on every frame (`tests/trace_real/test_private_park_economy.py::test_income_payouts_every_360_frames_over_17_rounds`,
  the whole-trace diff `test_private_wattle_session_p.py`; ES §2.3).
- [ ] **A3 Send cost and eco.** Done when: cash and income after every send in a trace match, for at least 10
  distinct send types including camo and regrow variants. Depends on: A0, A1. **Partial (`sim-a-econ`, 2026-10-19):
  eco done**: the income ledger of all six players of the three Battles TV traces balances (635 sends, 27 distinct
  (set, camo, regrow) incl. regrow and camo + regrow, Bananza x2, Dual Eco Boost and bank IncomeChange;
  `tests/trace_real/test_send_eco_ledger.py`, ES §8.1 / §2.3). Remaining: **cost** per send on an authoritative client
  (P1, `test_private_park_economy.py::test_p1_cash_per_send`). Status 2026-10-21 (branch `sim-p-audit`): **cost done**
  for 27 local sends of 9 distinct sets on session P's authoritative client (every purchase frame's cash drop =
  `quote().cost`, `test_private_park_economy.py::test_cash_per_send`); the camo / regrow **cost** is still unobserved
  on an authoritative sender (the local player bought none; the opponent's camo regrow sends only show on the
  receiver).
- [x] **A4 Queue head tick (G4).** (`e07945b`, goldens `02d7afa`, `semantics-v1` moved there; head ticks in its
  arrival tick, observed on Battles TV mirrors, A5 to confirm on an authoritative receiver.) Done when: the first
  spawn tick of a send into an empty queue matches (knob `gap:sent_head_first_tick` resolved and removed). Depends
  on: A3.
- [ ] **A5 Round-start rule and host slot** (ES#7, UNKNOWN 13). Done when: round starts match tick-exact for
  rounds 1-15 in a private match, with which client is host (slot 0) recorded for both accounts. Depends on: A0, A1
  (private match). Status 2026-10-21 (branch `sim-p-audit`): **guest half done.** Session P was recorded as the guest
  (`match.local_slot` 1, the host slot 0): all 17 round starts are tick-exact on both slots in the sim's new client
  mode (`MatchConfig.local_slot`; the guest keeps its own `(1, 6.0)` timer, schedules nothing, and takes every later
  timer from the recorded `SHostStartingARound` messages with the converted threshold: the fail-safe copy 1-15
  frames late, 4.0 − 2 dt at 1258, 2.0 − 8 dt at 14217; `test_private_park_economy.py::
  test_guest_round_timers_are_the_host_messages`, `tests/trace/test_client_mode.py`, ES §2.4). A4 confirmed on the
  authoritative receiver for free (heads at `−Interval + dt`). Left: the host half (P2, the second account hosting,
  not played) and the host-side scheduling ticks with two real clients.
- [x] **A6 Boost ready tick (G2) and Tower Boost first active tick (G3).** (`9f3c04a`, branch `sim-a-powers`, no
  engine change: the sim already matched. Mine Battles TV trace: the trackers are first ready after **901** float32
  updates, in frame 901, and the earliest use is the next tick. Tower Boost boosts **720** TOWERS phases with **721**
  modifier updates: the task is listed alive in frames 10817-11536 and dies in 11537. Tests
  `tests/trace_real/test_boost_ready_tick_mine.py`, `test_tower_boost_window_mine.py`; CONFORMANCE G2 / G3 closed,
  `_support.CONFIRMED` "ES#13" = 901, "ES#12" = 720. Caveat: seen on a mirror; P1 confirms that a local press also
  comes before the tracker update.) Done when: first-ready tick (900 vs 901) and the boosted-tick count (720 vs 721)
  are read from a trace and the sim matches; G2 and G3 closed in `CONFORMANCE.md`. Depends on: A0, A1 (a mode with
  powers).
- [ ] **A7 All three Boosts Only powers.** Tower Boost (scope, duration, cooldown), Bloon Boost (spawn window,
  children), Red Hot Spikes (placement, spread seed, persistence, ES#30; camo now applied, R1 confirms). Done when: a
  trace that uses each power at least twice diffs clean through the power's effect window. Depends on: A6 (and a
  match type that allows the Boosts Only powers; find out which in A1).
  **Partial (`9f3c04a`):**
  - Red Hot Spikes, 9 uses clean: swamp 182, 657, 982, 346, 627, 935 to tick 2972, and mine 5433, 8204, 8836 to 11560. This covers placement, spread seed 0 and persistence across round starts.
  - Bloon Boost, 2 windows clean: swamp 1348 and 1438.
  - Tower Boost, 1 full window clean (mine 10817-11537), plus 111 ticks of swamp 2861.
  - Swamp's clean region ends at tick 2973 itself, on a Heli dart position, because v3 records no aircraft; the plan said "through 2973".

  Missing: a second full Tower Boost window and Red Hot Spikes on camo bloons. Both wait for recording P1 (or S
  step 2 for camo): `tests/trace_real/test_private_park_powers.py` is pending on `_traces.py` key `private_park_P1`.
  Status 2026-10-21 (branch `sim-p-audit`): session P ran under **ClassicRules** (the private lobby offered no Boosts
  Only): the local Monkey Glue (9298: press + global lock 4.0 − dt in the use frame, tasks after the phases) and
  Improved Bloon Boost (17461) are clean, the opponent pressed none of Tower Boost / Slow / Bloon Boost. RHS on camo
  is closed by S (R1). Still missing for the letter: the second Tower Boost window and Bloon Boost twice on an
  authoritative client (a Boosts Only private lobby, or session T); `test_private_park_powers.py` skips with that
  reason.
- [ ] **A8 Camo and regrow unlock offset.** Done when: the first round each modifier is purchasable matches the
  sim (`BloonUnlockRoundOffset`). Depends on: A1. **Partial (`sim-a-econ`, 2026-10-19): bounds**: regrow bought in
  round 8 on mine, camo in round 14 on swamp, both allowed by the raw rounds; the mine bound excludes
  `camo_regrow_unlock_offset_applies = True` under offset 2 (`tests/trace_real/test_unlock_round_bounds.py`, ES §8.1).
  Remaining: the exact round from a purchase in the unlock round (P1,
  `test_private_park_economy.py::test_p1_camo_and_regrow_bought_in_their_unlock_round`). Status 2026-10-21 (branch
  `sim-p-audit`): **bound tightened to the sim's value**: the opponent's camo regrow Red (13079) and Blue (13195)
  arrive on session P's authoritative field in round 12 = `modifier_unlock_rounds` camo 12 (regrow 8); the local
  player bought no camo / regrow send and the menu state is not recorded, so round 11 is unobserved
  (`test_private_park_economy.py::test_camo_and_regrow_unlock_round` asserts the bound and skips for the lower one).
- [x] **A9 Sent-MOAB half health.** (`c472554`; traces 4 / 7 / 8 / 9, `tests/trace_real/test_sent_moab_health.py`, ES
  §8.3 "Verified"; no engine change.) Done when: a sent MOAB before round 30 shows half top-layer health in the trace
  and children at full health, as the sim does (ES §8.3). Depends on: A1 (rounds 18+; Sandbox is enough for the
  health, a real match for the round rule).
- [ ] **A10 Farm and bank payouts.** Payout per shot, shot spread, bank deposits, interest at the next round start,
  cap. Done when: farm cash and bank balance diff clean over 5 rounds with a 2/x farm and a bank. Depends on: A0, A1.
  Status 2026-10-21 (branch `sim-s-audit`): **Sandbox half done.** Session S (`sandbox_park_S`): a 2/0 farm and a 0/3
  bank over rounds 1, 2 and 4, the bank balance (recorder v5) equal every tick, deposits 694 / 763 / 780 with the
  truncated interest, the click paid the full 2162 (derived from the balance, `inputs` [s-bank]), both sales; diff
  clean to tick 7000 (`tests/trace_real/test_sandbox_farm_table.py`). Left: cash on an authoritative non-Sandbox
  client over 5 rounds (P1, `test_private_park_economy.py`) and the MaxMoney cap.
  Status 2026-10-21 (branch `sim-p-audit`): **non-Sandbox half and the cap done.** Session P's 1/3 bank (0/3 from
  11924, rounds 11-17 with cash compared every frame): +15 per banana, the truncated interest at every round start
  (75 → 82, 817 → 898), the **MaxMoney cap 5000** reached by the round-16 interest (4605 → 5000 at 16995) and held
  with deposits refused; the sim matches every frame (`test_private_park_economy.py::
  test_bank_balance_deposits_interest_and_cap`, the whole-trace diff). Left: a bank click outside Sandbox (never
  clicked in P).
- [x] **A11 Heli under the cursor outside Sandbox.** `SetCursor` (v3 traces) verified in Sandbox; check it in a
  real match. Done when: a non-Sandbox trace with a FollowPlayer Heli diffs clean. Depends on: A1. Status
  2026-10-21 (branch `sim-p-audit`): **done.** Session P's Heli (tower 611) in FollowPlayer for 3812 frames
  (10049-13860) on the recorded v4 movement target (the owner's cursor as the client applied it; the v3
  `cursor_x/y` holds the cursor only while the mouse button is down), then LockInPlace and Pursuit to the end: exact
  on every frame (`test_private_park_powers.py::test_heli_follow_player_span_has_the_recorded_target`, the
  whole-trace diff). The Pursuit over regrow bloons found and fixed the R8 redirect ([p-pursuit], A14).
- [ ] **A12 Farm vs eco in Sandbox.** Measure farm income against eco-send income over rounds directly in the game.
  Done when: a table of cash per round for farm-first vs eco-first is in `docs/simulator/engine_semantics.md`
  "Verified" section and says which of `meta.json` and the human sources (`research/strategy/build_orders.md`) is
  right. Depends on: A1 (Sandbox).
  Status 2026-10-21 (branch `sim-s-audit`): **farm half done.** The A12 table is written into ES §6.4 from session S
  (`test_sandbox_farm_table.py`): 2/0 farm 7 bananas × 60 = 420 per round, bank 694 / 763 / 780 per round. The eco
  half cannot be measured in Sandbox (HUD sends carry no eco); it is the §8.1 `IncomeChange` arithmetic verified by the
  A3 ledger. The farm-first vs eco-first comparison is therefore arithmetic on those two verified tables.
- [ ] **A13 Record results.** Done when: each of A2-A12 has an entry in `engine_semantics.md` "Verified against real
  trace", the matching gaps and knobs in `CONFORMANCE.md` are closed or deleted, and the `semantics-v1` pointer (C1)
  is moved for every engine change they caused. Depends on: A2-A12.
- [ ] **A14 Audit recordings and trace tests.** The list in `python_reference_audit_2026-10-18.md` "Recordings and
  trace tests that would settle the open points": R1-R8 (the user records; Sandbox where possible, R4 needs a
  private match) and T3, T5, T8 (trace scans and forced-bloon replay tests, no new recording). Done when: each item
  has a verdict in the audit doc, and every "probably wrong" item that a recording confirms is fixed with a trace
  regression test, its own golden commit (H4) and a `semantics-v1` move. Depends on: A1 (recorder per match type);
  the user plays R1-R8.
  Status 2026-10-19 (branch `sim-a-audit`): **T3 done, matches the game** (`tests/verify/test_ninja_sabotage_swamp.py`:
  swamp field 1 ticks 11700-11960, Ninja 911 slots 0-2 and RNG equal on all 261 ticks, Sabotage statuses on 5033
  bloon-ticks; the 11896 miss was a replay artefact; no engine change). **T5 done, no tie case** (`tools/trace/
  scan_strong_ties.py`: 21685 Strong-mode evaluations, 254 shots, park Glue Gunners; E5 stays unobserved, no port).
  **R4 not closable under Boosts Only** (needs an opponent Knock Out / Team Tower Stun). R1, R2, R3, R5, R6, R7, R8,
  T8: tests ready in `tests/trace_real/test_sandbox_audit_session.py`, pending session S.
  Status 2026-10-21 (branch `sim-s-audit`, session S recorded: `sandbox_park_S` + top-up `sandbox_park_S2`): **R1
  confirmed** (the RHS pile pops camo: 12 camo hits of 39 in S, 19 of 19 in S2); **R3 confirmed and fixed**
  [s-sentry] (a sold Engineer's sentry is flagged, runs one more Process and leaves the next tick: S 12486 → 12487,
  S2 4176 → 4177; Python + C++, `test_sentry_outlives_its_engineer_by_one_process`); **R5 decided and fixed**
  [s-bolt] (Lightning Bolts' first bolt gets no bloon: S 9321, 13 camo Reds in range, no damage; Python + C++,
  `test_lightning_bolts`); **R6 matches** (the out-of-range shuffle slot is 0.0, both S uses); **T8 matches** on 9
  placements at 24-32 towers (no exact-y tie occurred, N3's partition case unobserved). **R2, R7, R8: no data**
  (S2's expiring sentries had no target; every Dart stands on land; no pursued bloon regrew); the tests skip with
  the top-up each needs. Both traces diff clean (`test_sandbox_session_s_diff.py`: S through 16351, then only the
  local income timer by one dt at the leave-match transition; S2 all 11 969 ticks). Goldens unchanged by the two
  engine fixes (no golden match reaches them); `semantics-v1` moved to `286bc6f` (coordinator, 2026-10-21) for
  [s-sentry] and [s-bolt].
  Status 2026-10-21 (branch `sim-p-audit`, session P recorded: `private_wattle_P1`): **R8 confirmed and fixed**
  [p-pursuit] (a Heli's pursuit target that regrows is followed: P 16809 Yellow 4359 → Pink 4429 with the exact
  Pursuit step toward the Pink, 17039 Red 4476 → Blue 4479; the 237 pop cases stay step-0 re-picks; Python
  `aircraft.on_bloon_upgraded` + C++ `air_on_bloon_upgraded`, `tests/verify/test_heli_pursuit_regrow.py` with the
  two engines digest-equal, `test_private_park_powers.py`). Goldens unchanged (no golden match has a pursued bloon
  regrow); `semantics-v1` moved to `1305318` for [p-pursuit] and [p-wave] (coordinator). R2 and R7 stay open (top-ups).
  Also found by P's exact-compare replay and fixed: [p-wave], a sent wave's timer starts at the raw `−Interval`
  (YellowGroup1 one float32 ulp off before; no spawn tick moves; ES §8.3, `tests/verify/test_sent_wave_start_timer.py`,
  Python + C++ engine and observation); `semantics-v1` moved with it.

## Phase B: the decision layer (kill finder, vulnerability finder, belief, planner, evaluation)

Status (2026-10-18): B1 and B4a done 2026-10-17 (merged to main). Rebuilt around the goal the same day; five
branches are in flight (`dec-kill`, `dec-vuln`, `dec-belief`, `dec-plan`, `dec-eval`, one agent each). Ids B1-B5
keep their subject (B3 unchanged, B2/B4b widened, B5 changed from scripted-configuration tables to best-response
evaluation); B6 is retired; B7-B11 are new. Items are listed in dependency order, not id order. Contracts of the
new modules: `docs/decision/DESIGN.md` "Design of record (2026-10-18)".
Audit 2026-10-21 (branch `roadmap-audit`, main `6f6a84d`; per-item table `docs/review/ROADMAP_AUDIT_2026-10-21.md`):
every `dec-*` branch named above is merged. Done: B1, B3, B4a, B5, B11. Partial: B2 (its banking-opponent test
failed on main; obsolete since `dec-inside-out`, restated by `dec-b2-fix`), B4b, B7, B8, B9, B10. Proposed criterion changes (for the coordinator / user): B4b, B7, B9, B10.
Still waiting on a coordinator evaluation: B10 (planned player vs the meta line).

What one decision tick (0.1 s) does once B11 lands:

```
belief (B4b)          opponent cash interval, eco, banks, powers + cooldowns, queued sends, view latency
kill finder (B8)      enumerate_sends(our cash, our powers)        x  their board + their reactions (B3)
vuln finder (B9)      enumerate_sends(their cash bound, powers)    x  our board  + our reactions (B3)
reserve (B2)          R(t) per checkpoint (they bank until round r)
planner (B10)         next step of the searched line, subject to: no unheld hole now or at a checkpoint
-> a robust kill: send it now | a hole: close it (reaction or buy) | else: the line's next step
```

- [~] **B7 Rush enumeration** (branch `dec-kill`; `bloonsim/decision/rushes.py` `enumerate_sends`). Every send plan
  a sender can afford: bloon type x count, camo / regrow, mixed waves, spacing (back to back or timed), Bloon Boost
  and the offensive powers of the loadout, from a cash amount or interval and the sender's unlock round; cheapest
  first. Replaces the homogeneous rushes of `analysis/sends.py` `affordable_rushes` (line 592: one variant x n,
  optional boost). Done when: a test lists, for fixed cash and round, every affordable plan (none missing, none
  unaffordable, prices from the send quote), and the time per call is measured. Depends on: nothing.
  Audit 2026-10-21 (`roadmap-audit`): **all clauses met except "none missing"; criterion change proposed.**
  Merged in `15aa43d` (lattice + kill finder). What passes (`tests/decision/test_killfinder.py` +
  `test_lattice_coverage.py`, 13 passed on main `6f6a84d`): fixed cash and round, every plan affordable, variants and
  unlock rounds from the send catalogue (the engine quote), all-out purchase ticks equal `plan_dispatch`, spacing and
  delay kept, calendar gate, Bloon Boost modes only when ready; the minimal MOAB-class and the 4 cheapest
  single-class plans are always added (`97652bc`, `59fb682`). Time per call: DESIGN "Per-decision overhead" (kill
  lattice of 256 plans 14.8 -> 4.0 ms) and "As of act-fast" (4.5 ms `base`, 1.3 ms Park r22; threat lattice 0.85 /
  0.19 ms). "None missing" does not hold by design: the lattice is bounded (Pareto front of 8 variants, 8 pairs,
  5 cash fractions, at most 40 sends, 960 plans cut to `kill_finder_plans` 256), and the order is level first (full
  cash first), not cheapest first. Proposed: "every plan of the bounded lattice is affordable, priced by the quote and
  dispatched exactly; the minimal MOAB-class and cheapest single-class plans are always in it; the time per call is
  measured". Ticks once that wording is accepted.
- [x] **B3 Full reaction set and one policy** (subject unchanged; branch `dec-vuln`, `018075e`..`a77ee13`). The defender's reactions inside
  a fork: Tower Boost, Red Hot Spikes, the other loadout powers, farm sells plus emergency buys, targeting changes,
  abilities. ONE policy object is shared by the fork and the live player, so the fork's defender does exactly what
  the player would do at that moment (today the fork's only reaction is Tower Boost, `analysis/_core.py:437-441`,
  fired at first spawn, while the scripted layer withholds the last boost until round 14: `meta.json:120`,
  `players/scripted.py:942-945`). Done when: the fork and the match player call the same policy object, and a test
  shows the same held / not held in the fork and in the played match for a boost-dependent rush and a sell-to-buy
  rush. Depends on: B1.
  Status 2026-10-18 (`dec-vuln`): done, pending merge. `decision/reactions.py`: the catalogue (Tower / Track powers
  with the keep-last rule of `meta.json`, sell-and-upgrade, emergency buys, targeting, abilities) and
  `ReactionPolicy` (trigger on the RBE of sends started on our field or a leak, reaction delay, retries), owned by
  the SearchPlayer and copied into every vulnerability fork; the scripted power reflexes are off when
  `SearchConfig.vuln_finder` is on (default). `tests/decision/test_vulnfinder.py`: fork == played match (verdict,
  lives, leak tick, reaction ticks) for a Tower Boost-dependent rush with and without the boost, a Red Hot Spikes
  rush and a sell-and-upgrade rush. The kill finder calls the shared helpers; its model of the *opponent's*
  reactions keeps its own timing rules (Tower Boost at first spawn, Red Hot Spikes timed to the leak), which is a
  model of them, not our policy.
  Audit 2026-10-21 (`roadmap-audit`): still done. `test_vulnfinder.py` (fork == played match for the boost-dependent,
  Red Hot Spikes and sell-and-upgrade rushes) passes on main `6f6a84d` (with `test_robust`, `test_forkpool`,
  `test_spend`: 40 passed).
- [~] **B8 Kill finder** (branch `dec-kill`; `killfinder.py`, wired as the kill check). **Status 2026-11-01, the
  forward plan (owner's core restated; review §6.6):** Status 2026-11-01 (`dec-kill-human`, not merged): the
  pro reaction model is in (`decision/humanreact.py` + `human_reactions.json`, 3245 pro rush events: first-spend
  delay and catalogue per threat class; new fork reactions `powers` / `abilities`, class delays, the pro build
  `focus`; `pro_positions.py score --kill-model human`); off by default (champion 0 unchanged; the player hook in
  `SearchPlayer._defender_model` is not wired). Diagnosis of the 22 false kills: 10 the human's reaction, 5 the fork
  vs the replay of the human's own inputs, 4 engine fidelity, 3 the record's window; with the model "robust kill"
  precision 0.043 -> 0.059 (0.062 -> 0.077 reproducible), recall unchanged 0.2: the missing reactions are the
  *execution* kinds (heli move_target, Dartling aim, track-power placement, the pro's tower choice), not the delay.
  Status 2026-11-01 (`dec-aim`, not merged): the Dartling / Mortar aim is in as an engine stand-in for every
  player's hand aim (`MatchConfig.hand_aim` "auto", default; `engine.weapons.auto_aim_point`, Python and
  `fs_weapons.cpp`; real-trace replays run "off"), plus `live/aim.py` `AimPolicy` for the live game (wired
  2026-11-01 by `live-aim-act`: `LiveLoop._decide` appends it, the actuator moves the pointer for the Dartlings'
  shared hover point and clicks the Mortar's target screen; see E2). Park, 0-0 Dartling at the book spot, 24 sent Reds: nobody aims 14 popped /
  10 leaked; fixed aim at the nearest track point 24 / 0; re-aim every 6 ticks 24 / 0; the stand-in 24 / 0
  (DESIGN.md "Hand-aimed towers"). The one open finder item is the **human reaction in the
  robust test**: a kill is robust only if it still kills when the opponent reacts as the recorded pros did (the
  dataset's rush events carry the defender's reaction delay, the power delay and what was bought; fit the delay
  distribution and the reaction catalogue from them, play them on the opponent's side in the kill fork). Measured
  on the D9 positions: precision of "robust kill" against what happened, today 0.04 (1 of 23). Done when: precision
>= 0.5 on the reproducible positions with recall kept >= 0.8 on the recorded kills, and no bot death to a rush it
  judged held in the paired run. Then the kill check is switched on in every run again. Forks each B7 plan on the
  exact engine against the opponent's board from the belief; verdict kill / not kill / unresolved. Robust to the
  opponent's reactions: the B3 policy on their side, with emergency buys and sells up to the belief's cash upper
  bound. An unresolved fork escalates to a longer fork and never counts as a kill. Runs every decision tick within a
  fork budget per 0.1 s decision (cheapest first, stop at the first robust kill, cache by board signature). Done
  when: tests show a known lethal rush found (including a blimp kill and a kill that needs Bloon Boost), a rush that
  a reacting opponent holds rejected, no kill verdict with rush bloons alive at the horizon, and forks per decision
  and wall time per decision on the pool are recorded in `docs/decision/DESIGN.md`. Depends on: B7, B3 (a
  Tower-Boost-only reaction stub until it lands), C3 and C5 (done).
  Status 2026-10-18 (`dec-forkpool`): unresolved forks escalate (re-run once with the horizon x 2 within the think's
  budget, recorded in `kill_trace`), and forks per decision and wall time per decision on the pool are recorded
  (DESIGN.md "Fork executor and budgets": kill think 0.19-0.46 s on 16 workers vs 0.53-1.96 s in-process on the four
  test boards). Shares the executor and the per-cycle budget with B9 (see B9's status).
  Status 2026-10-19 (`dec-bound`): the opponent's sell-and-upgrade reaction spends the opponent cash model's
  estimate (`decision/bounds.py`, `SearchConfig.cash_bound`, default `lenient`; DESIGN §9), not the belief's upper
  bound: "fragile" = a reaction saves them with the estimate plus slack. `cash_bound="worst_case"` keeps the old
  bound (tests run under both).
  Status 2026-10-19 (`dec-cashfix`): the defender's cash is no longer cut to one payout mid-rush (the eco cap took
  any positive-eco wave, a ZebraGroup1 rush included, so "fragile" read as "robust" exactly then); with the cash
  shown it is the measured value. The regime is in every kill trace row and in the kill gate's "not a kill" key
  (a switch to `banking` re-forks).
  Status 2026-10-19 (`dec-trigger`, user: "the kill check is constant"): the `kill_min_cash` gate is replaced by
  the kill gate (`SearchConfig.kill_gate="cheapest"`, `killfinder.KillGate`; DESIGN.md "Reaction triggers and the
  kill gate"): a due kill think runs whenever the lattice for our cash + the next payout (+ eco sell value) holds a
  plan not already known to fail against this opponent (earlier "not a kill" verdicts and their subsets, dropped
  when the opponent's board, lives, powers, cash bucket or the round change); a kill one payout away is a
  `kill_pending` (eco keeps its cost through the capped checkpoint reserve); a sell-funded kill sells eco towers
  first; per-match counts in `SearchPlayer.kill_gate_stats`. Measured (Park, search vs meta to round 22): kill
  thinks run 56 of 143 due -> 139 of 144, on rush events 2 of 15 -> 18 of 20, kill forks 869 -> 2349; kills sent
  4 -> 3 (one through `kill_pending`, sent at the payout).
  Open: the kill thinks still follow the 3 s period between events; the kills the finder found in that match did
  not kill the real opponent (fork vs real disagreement, not investigated here).
  Status 2026-10-19 (`dec-robust`, DESIGN.md "Defender model"): the defender's income reaction chooses each second
  between cheap upgrades, the dearest affordable upgrades and a placement of its loadout's cheapest useful tower
  (book / coverage spot, `reactions.placement_candidates`) by one lookahead sub-fork per option
  (`kill_defender_forks` 3, counted in the budget); robust = kills the joint reactions and the income model without
  the eco sell; the defender reacts after the dataset's p10 reaction delay (hand-set 72 ticks), recorded per verdict.
  On replays of the DIAG_BR games all 3 sent kills that cost br nothing (and all 7 robust kill thinks) are fragile
  under the model; a planted lone-BFB board flips robust -> fragile only with the lookahead's placement.
  Audit 2026-10-21 (`roadmap-audit`): **partial; two test clauses missing.** Met: a known lethal rush is found and
  confirmed by an exhaustive run (`test_killfinder.py::test_finds_known_lethal_rush`, park / offside r13 / r22,
  `15aa43d`, `dd62f80`); a rush that a reacting opponent holds is rejected as fragile
  (`test_reactions_can_save_the_defender`, `test_defender_cash_decides_robustness`,
  `test_robust.py::test_placements_make_the_lone_bfb_fragile`, `decdcfa`); a kill is a death only, an unresolved
  fork is never a kill and escalates once (`test_forkpool.py::test_unresolved_fork_escalates_once_within_budget`,
  `test_frozen_defender_cap`); forks and wall time per decision on the pool are in DESIGN "Fork executor and
  budgets" (`6b54082`). Missing: a test that asserts a **blimp kill** (the only one pinned is the lone boosted BFB
  under the old frozen model, which the default defender model makes fragile; the park r22 BFB kill is DESIGN prose)
  and a test of a kill that **needs Bloon Boost** (kill with the boost, none without). Outside the done-when and
  still open: the kill think runs on the 3 s timer plus rush events, not every 0.1 s tick (the anytime loop,
  `verdict_cache`, is off by default).
- [~] **B4b Belief rewrite** (subject widened; branch `dec-belief`; `belief.py`). Opponent cash as an interval from
  the exact income model (payout ticks, eco, farms, banks and interest, village discounts), tightened by observed
  spending (towers, upgrades, sells) and inferred sends (bloons appearing on our track); powers and cooldowns from
  activations (already derived, B4a); queued opponent sends kept and paid (today removed and unpaid,
  `decision/belief.py:51-57`); the opponent's field seen through a view latency (`UnknownsConfig.network_latency_s`
  is 0 today). Done when: a true-bound test holds (the interval contains the true cash at every income tick over full
  matches against several opponents, including a bank user and a heavy sender), the interval width is reported, and
  the sim's observation of the opponent field lags by a sampled latency. Depends on: B4a; latency values from A5 and
  E6.
  Status 2026-10-18 (`dec-belief`): done except the lagging observation. `decision/belief.py` `OpponentBelief`
  (cash / income intervals, banks as an all-money-produced bound, village discount range, farms, powers with a
  ready window) and `decision/sendinfer.py` (sends inferred from the bloons on our track and the natural schedule:
  composition, price range, purchase window); the SearchPlayer uses it by default (`SearchConfig.belief`). True-bound
  test `tests/decision/test_belief.py` (bank user, farm user, pure eco; every sample inside, widths printed); waves
  match the true purchases one to one in a meta-vs-meta match. Only the visible spawning wave is kept in the belief
  state (the hidden queue is in the cash bound, as a player sees it). Open: the latency is a parameter of the belief
  (`latency_s`, purchase windows and stale sells), but the observation itself still reads the authoritative field
  (an engine/observation change, outside this branch).
  Status 2026-10-19 (`dec-bank`, user decision: the live bot reads the opponent's cash, income and queue from memory):
  the **visible path is the design of record**. The harness plays every match under `VisibilityConfig.memory()`
  (`--visibility hidden` for the old comparisons, stamped in every summary); the cash model plans with the shown
  value (age capped at one 2 s net tick, at most one payout added), projected as cash + income x payouts with no
  slack, cap or banking regime; the belief takes `queue_visible` from the Observation (DESIGN 9.0). The interval /
  eco rule / banking regime remain for the hidden path only (screen fallback), legacy; the planned banking rework
  for it (DIAG_BR fix 3: estimate 1.3-25x the truth late) was dropped.
  Audit 2026-10-21 (`roadmap-audit`): **partial; criterion change proposed.** Met: the true-bound test
  (`tests/decision/test_belief.py::test_true_cash_inside_the_interval`, slow; `01ca7b0`, `c20c0a8`: a bank user
  (park `bank_farmer` to r19), a farm user (offside `pool:greedy_farm` to r12), a pure eco sender (the_rift `meta` to
  r16); every per-tick sample inside, widths printed); sends inferred from our track and paid in the cash bound
  (`decision/sendinfer.py`), the queue read from the Observation under the memory view (`59fb682`).
  Missing: a heavy-sender opponent and full-length matches (the runs stop at r12-19); the sim's observation of the
  opponent field does not lag (`UnknownsConfig.network_latency_s` delays commands, not the view; the belief's
  `latency_s` is 0 in the sim and comes from `Importer.mirror_latency_s` only live). Since `dec-bank` (user decision
  2026-10-19) the visible path is the design of record and the interval is the hidden-path fallback. Proposed: keep
  the interval clause for the hidden path (add a heavy sender), and replace the lag clause by "the visible cash is the
  shown value aged by the measured mirror lag (E8 importer), with a sim test that samples that lag".
- [~] **B9 Vulnerability finder** (branch `dec-vuln`; `vulnfinder.py`). **Status 2026-11-01, the forward plan (owner's
  core restated; review §2d, §6.5):** the finder is kept as the always-on check and re-calibrated, in this order,
  each step measured on the D9 pro positions (`tools/pro_positions.py score`: recall on the leaks pros took,
  precision on the holds, minutes per run) before any match run. (a) **Three verdict classes instead of one**: a
  rush the opponent can afford *now* (exact cash from the memory read; the belief only when the feed is absent) is
  *must hold now*; one affordable only by a later checkpoint is *hold by then* (buy the fix when it is needed, not
  now); one affordable but outside the pro rush profile for that round (`PRO_DATA_TO_DEFAULTS` §3b: rush rate,
  size and composition by round from the 320 matches' rush events) is *watch* (no hold, re-checked every decision).
  (b) **Leak tolerance from the pro profile** (lives pros lose by round) replaces the hand `leak_tolerance` table: a
  pro holds thinly and takes small leaks on purpose. (c) **Pre-empt or react, decided per threat**: the reaction
  window = the sent rush's travel time to the first leak minus the measured live latency (think results land
  42-122 ticks late, E6); if the holding reaction (B3) fits in the window after the send appears, the threat is
  handled in real time and no cash is held; if not, the fix is pre-bought by the tick it is needed. The window and
  the fix's placement time come from forks, not constants. (d) **Verdicts voted over 5 RNG samples** by default
  (holds flip 75-83 % on one sample). Done when: on the D9 positions, recall on pros' leaks >= 0.8 at precision
>= 0.8 with the three classes, and the share of pro-opening decisions that hold eco for a threat falls from 94 % to
  the pros' own rate (from the profile); then the finders' first paired run. The opponent's affordable rushes (B7 over the
  belief's cash upper bound and their powers) forked against the bot's board with the bot's B3 reactions; verdict
  held / not held, with the reaction that holds; a hole is closed by a reaction, a buy, or by dropping the line step
  that opened it. Replaces the 30 % lives tolerance (`decision/config.py` `threat_tolerance_frac = 0.30`): a leak is
  acceptable only when the planner's line still holds against best response (B10), not because it is under a
  fraction of current lives. Unresolved forks escalate as in B8. Done when: the tolerance is gone from
  `SearchConfig`, tests show holes found and closed (including a blimp hole and one that is open only while Tower
  Boost is on cooldown), two consecutive leaks cannot both pass, and B8 and B9 share one measured fork budget.
  Depends on: B7, B3, B4b.
  Status 2026-11-01 (`dec-threat-classes`, (a)-(d) built behind behaviour keys, set in `behaviours/pro.json`; champion 0
  unchanged; DESIGN.md "Threat classes"): the profile `decision/rush_profile.json` (165 normal-rules pro matches of the
  320), the classes watch / must (pre-empt or react by the window rule) / hold_by, the profile tolerance and the 5-sample
  majority vote. **Measured, target not met:** D9 (400 positions, 194 vulnerability rows) with reactions precision /
  recall 0.866 / 0.439 (champion 0) -> 0.855 / 0.447 (`pro`: the vote changed 2 verdicts); at the profile tolerance
  (breaks beyond it vs pros who lost more than it) 0.789 / 0.413. The classes do not touch these verdicts (they decide
  what is held, not what breaks); the misses are small early leaks (49 of 74 at most 12 lives, 29 in rounds 1-2) that
  the 30 s forks do not reproduce, so recall is a fork-fidelity question next, not a threshold one. Planted pro-opening
  log (`tests/decision/test_threat_classes.py`, rounds 3-14, 24 decisions): decisions holding eco for a threat 100 % ->
  38 % (rounds 3-18: 100 % -> 53 %); the pros face a rush in about 27 % of their player-rounds 3-14 (profile rate).
  The profile tolerance is stricter than the hand table (0-12 lives; pros lose 0 in most rounds). Open: the react
  class trusts the cash on hand when the send appears (no reserve), unmeasured in a match; the paired run.
  Status 2026-10-18 (`dec-vuln`): first version. `decision/vulnfinder.py` `find_vulnerabilities` (opponent lattice
  from `rushes.enumerate_for_state` with the belief's cash bound and Bloon Boost window, strict native forks with
  the B3 policy, no-reaction / monotone-joint / cheapest-holding / rescue sets, the armed set, report worst first),
  `fix_with_reactions`, wired as the threat check (`SearchConfig.vuln_finder`, default on; `legacy_threat` preset),
  every fork in `SearchPlayer.vuln_trace`; checkpoints take its verdict (`checkpoints.reserve_schedule(judge=)`,
  `vulnfinder.checkpoint_judge`). Budget 24 forks / 60k ticks per think (as B8), measured 1.5 forks per 0.1 s on one
  core. Open: the tolerance is still there (`vuln_tolerance_frac` 10 % + the no-rush baseline's leaks) until B10;
  a blimp-hole test.
  Status 2026-10-18 (`dec-forkpool`, B8 + B9): one fork executor for both finders (`decision/forkpool.py`:
  in-process or a persistent spawn pool, `SearchConfig.fork_workers`; base sent once per think, speculative
  prefetch, budgets counted on consumption so decisions are identical on any worker count; hard failure on a Python
  tick, a dead worker or a stale build); unresolved forks escalate once (horizon x `fork_escalate` = 2) within the
  think's budget and the trace says so; one budget per decision cycle shared by both thinks (`fork_cycle_forks` /
  `fork_cycle_ticks`, priority rule `fork_priority`). Measured (DESIGN.md "Fork executor and budgets"): batch forks
  per 0.1 s 0.75-1.26 in-process, 2.7-3.5 on 4 workers, 4.0-5.9 on 8, 6.0-9.2 on 16 (park / offside, rounds 13 / 22);
  base transfer 40-53 KB, ~2 ms each way; a SearchPlayer-vs-meta match to round 20 is identical with the pool on and
  off, threat think p50 0.31 -> 0.13 s, p95 2.58 -> 0.78 s. Open for B8 / B9: the design-of-record cadence (every 0.1 s)
  needs an anytime search that reuses verdicts across ticks; the shared cycle budget is off by default (no cap).
  Status 2026-10-19 (`dec-fixes`, docs/decision/REVIEW_CORRECTNESS_2026-10-19.md): verdict semantics fixed (DESIGN.md
  "Verdict semantics after the correctness review"): an exhausted report is never safe (`VulnReport.complete` /
  `status`; every plan's no-reaction fork before any reaction set); event-tick forks start with the decision's
  reaction pending (simulator == live `early_submit`); the counter-rush survive check forks the live armed set only;
  kill / counter-rush orders are re-checked for affordability; the kill finder's defender gets the cash upper bound;
  the kill finder caps forks at the no-rush fork's first leak and models the defender spending its income (`income`
  reaction): the park search-vs-meta kills that never killed were the frozen defender, not I3 / I4.
  Status 2026-10-19 (`dec-react`, user: "react in real time to a rush"): rush events (DESIGN.md "Rush events and
  reaction cadence"). A rush on our track (the replay dataset's definition, or the policy's trigger) is an event:
  the armed reactions fire on that decision (`react_delay_s` 0; `early_submit` lets a live runner send them before
  any think), the vulnerability re-check runs at once against the wave on the field (no baseline; candidates the
  cash now pays; result after `rush_latency_ticks` = 12), the timers restart from it; the live verdict uses a
  per-round leak tolerance (`leak_tolerance_lives`: 25 lives before round 10, 10, 4 from 13, 0 from 22; a held loss
  is logged `accept-leak`, no fix bought). Measured (B3 boards, a search-vs-meta match to round 24): event 1-6 ticks
  after the wave's first spawn, the reaction decided 0-7 ms into that decision when the armed set's gate is
  reached, else 12 ticks later when the re-check's arming applies; verdicts 13-18 ticks after the first spawn;
  event thinks 44-169 ms p50 on 8 workers, 159-683 ms in-process (tables in DESIGN). Open: the tolerance table moves to
  `dec-bound`'s `bounds.json`; the reaction trigger is still the arming's RBE gate (not the rush's cost).
  Status 2026-10-19 (`dec-bound`, user decision: lenient, tunable bounds because the bot reacts in real time): the
  opponent's plans are enumerated against the cash model's estimate (`bounds.live_cash`, preset `lenient`; Bloon
  Boost only once surely off cooldown) instead of the upper bound x 1.1 + 100, and the leak tolerance table moved to
  `decision/bounds.json` (`leak_tolerance.lives` = "0:35,10:15,13:5,22:0", the single source;
  `SearchConfig.leak_tolerance_lives` None = that table, a string overrides it, "" = the 10 % rule of the legacy
  presets; one parser, `config.leak_tolerance`), the same table the planner's judge reads. Tuning from real
  matches: FEATURE_QUEUE §4.
  Status 2026-10-19 (`dec-trigger`): the reaction trigger is chosen per arming by the finder
  (`reactions.Trigger`, `SearchConfig.react_trigger`: `class` default, `price`, `rbe`; recorded in
  `VulnReport.trigger` and armed live with the result, so fork and play fire on the same tick by construction;
  B3 acceptance unchanged, `tests/decision/test_trigger.py` checks every kind). `class`: the first spawn of a wave
  whose bloon type is in a plan judged with a reaction set, minus the opponent's eco classes of the last 120 s.
  Measured first reaction after the rush's first spawn (forks = play; gate = half the plan's RBE): base board 89 ->
  5 ticks, rhs 305 -> 5 (broken -> held), farms never -> 5 (broken -> held), a cheap 6 x PinkSpaced1 rush on a weak
  round-6 board never -> 3 (broken -> held). Open: an eco wave of a class that a judged plan shares fires the
  armed set (first appearances of a new eco class); the forks cannot see that cost. In the search-vs-meta match
  to round 22: 3 class triggers (2 on new eco classes at rounds 4 / 6, the round-13 zebra rush), lives 150 either
  way; on the planted boards the live SearchPlayer's reaction ticks are unchanged (its periodic think had armed no
  set for those plans; the event re-check's RBE gate fired).
  Status 2026-10-19 (`dec-cashfix`, review 4.1): the opponent's remaining lattice at a rush re-check is no longer
  enumerated from a cash near zero: only eco-ratio sends (>= 0.035 income per dollar) that do not spend a bank cap
  the hidden-cash estimate (a planted 24 x GreenGroup1 rush mid-eco: 1642 vs the old 549, true 1148); the regime
  (`eco` / `banking:<p>`) is in every vulnerability trace row, and a switch to `banking` makes the check due at once
  (it is part of the threat skip signature).
  Status 2026-10-19 (`dec-robust`, DESIGN.md "Verdicts robust to what the opponent controls"): a hold must hold at
  every start offset (`threat_start_offsets` 0 / 6 / 18 / 36 ticks; offset forks only after a hold, the worst offset
  is the plan's outcome, unforked offsets make the plan unjudged); the threat budgets x `threat_offset_budget` 2.5.
  Exhaustive thinks on the B3 boards: 3-7x the forks, 2-8 of 12 one-tick holds break at a later start; the verdict
  cache's threat mismatch rate 10-27 % -> 0-11 %; Park search vs meta (seed 1, 8 workers): dead at round 19 with
  one start tick, 150 lives at round 22 with the offsets, 13.9 -> 41.5 forks per threat think, latency p50 0.12-0.16
  -> 0.65 s, p95 0.55-0.81 -> 2.05 s. The planner's `checkpoint_check` keeps one start tick (its stored
  lines; `find_vulnerabilities` defaults to `(0,)`) until its owner adopts the offsets.
  Status 2026-10-19 (`dec-powers`, DIAG_BR fixes 1, 2, 8; DESIGN.md "Power scarcity, eco stream in forks, lattice
  coverage"): an armed set's powers fire only on the judged rush (power gate: a rush-class wave or the window price
  at max($250, half the plan)); a scarcity price puts every set without a power use first; before round 17 the last
  2 uses of each power go only to a lethal plan; the opponent's observed eco stream is replayed in every fork (fork
  == match on a scripted eco + rush test, B3 acceptance unchanged; the horizon counts the eco queue time); the
  minimal MOAB / BFB / ZOMG plans (with and without boost) are always judged. Parameters in `bounds.json`
  `power_policy` (live player only; the planner's judge unchanged). Measured with the diagnosis tooling (DIAG_BR
  status): fix 1 on its ten games 1 -> 3 wins, Tower Boost rounds before r17 2.2 -> 1.0; all three on a stopped
  partial sample of 15 games (before the dec-robust merge) 5 -> 3 wins (pair Elo -47, interval across zero), the
  never-looked losses now judged and unaffordable (class c). Open: class c remains the loss mode (over-defence
  before r15, counter-rush race: DIAG_BR fixes 5, 6); the bot still dies at r19-22 with power uses left.
  Status 2026-10-19 (`dec-spend`, DIAG_BR fix 5, DESIGN.md "Spending rules"): early defence rule. Before round
  `early_defence_round` (15, `bounds.json` `spend_policy`) a failing think buys a fix only for plans beyond the leak
  tolerance that the opponent's cash estimate affords now plus one payout (the field rush always qualifies); a held
  base-plan step is preferred; a report with every failing plan skipped buys nothing and pauses no eco; each skip is
  logged. Unit-tested only (no match evaluation: user rule 2026-10-19). Open: in the `banking` regime the estimate
  ramps to the worst case (DIAG_BR fix 3 status: 24 of 24 losses plan with 1.3-25x br's true cash), which blunts it.
  Audit 2026-10-21 (`roadmap-audit`): **partial; two criterion changes proposed.** Met: holes found and closed by a
  reaction, with fork == play (`test_vulnfinder.py`: Red Hot Spikes only, farm sell + upgrades only, nothing holds;
  `a77ee13`); a Tower Boost-dependent hole (16 x Pink + boost: broken without Tower Boost, held with it,
  `test_fork_equals_played_match_boost_dependent`); B8 and B9 on one executor with one shared, measured cycle budget
  (`6b54082`, DESIGN "Fork executor and budgets"; `fork_cycle_forks` 0 = no cap by default). Missing: (1) no test
  forks and closes a **blimp hole** (`test_spend.py`'s round-18 BFB is a planted report; `test_lattice_coverage.py`
  only enumerates the MOAB-class plans); (2) "the tolerance is gone from `SearchConfig`": `threat_tolerance_frac`
  0.30 (checkpoint schedule without a judge) and `vuln_tolerance_frac` 0.10 (the `""` legacy rule) remain, and the
  live rule is the per-round `bounds.json` table (user decision 2026-10-19, `dec-bound`); (3) "two consecutive leaks
  cannot both pass": no test, and under the per-round table two leaks inside it both pass by design. Proposed:
  (2) -> "the leak tolerance is the `bounds.json` per-round table with one parser; the fraction fields are legacy
  presets only"; (3) dropped, or made cumulative over a round window (needs the user).
- [ ] **B2 Reserve schedule per checkpoint** (**retired 2026-11-01**, review §7.8: the pro profile tracker of
  `PRO_DATA_TO_DEFAULTS` §3b replaces the reserve schedule; the code stays, off by default) (subject widened; branch `dec-belief`; `checkpoints.py`
  `reserve_schedule`). The opponent can bank until calendar round r; R(t) is the cash (or defence) the bot must have
  at t so that each checkpoint's best affordable rush is held. Built on `analysis/eco.py` `max_cash_at` (line 369)
  and `latest_safe_buy` (line 505). Done when: B9 and B10 consume R(t), and a test with a banking opponent no longer
  kills the bot at the checkpoint. Depends on: B4b; B9 for the held test.
  Status 2026-10-18 (`dec-belief`): `decision/checkpoints.py` `reserve_schedule(belief, bot_plan)` (checkpoints
  from the send catalogue and the cash bound, opponent bound from `analysis/eco.py` `max_cash_bound`, strongest
  affordable rush families, held / plan steps needed / reserve / deadline by forks) and `reserve_at` (R(t)); the
  SearchPlayer hook (`SearchConfig.checkpoint_reserve`, off by default) keeps R(t) out of eco and buys the needed
  steps. Banking-opponent test (`tests/decision/test_checkpoints.py`, `checkpoint_banker` on shipwreck): the base
  plan dies on round 14 without R(t) and survives with it. Open: B9 / B10 consuming R(t); held is judged with the
  rush sent now against the planned board (the checkpoint's natural round is not added).
  Status 2026-10-19 (`dec-bound`): the schedule takes the opponent cash model (`reserve_schedule(cash_model=)`, the
  player's `SearchConfig.cash_bound`, default `lenient`: DESIGN §9) instead of the projected upper bound; R(t) is
  capped per checkpoint at half the plan's cost and one round of our income, and a checkpoint that not even the
  whole plan holds keeps no reserve (`Checkpoint.unheld`). Meta line vs eco-greedy on park to round 16: the longest
  eco freeze by R(t) is 0 ticks with the lenient model vs 3636 (more than a round) with the worst case; income at
  round 16 615 vs 399 (`test_capped_reserve_never_freezes_eco_for_more_than_a_round`).
  Status 2026-10-19 (`dec-cashfix`, DESIGN §9.1): the cash model is split into a measurement side (the opponent's
  cash shown by the memory reader: that value, aged by the mirror lag; no cap, eco rule or slack) and a behaviour
  prior (`bank_frac`, `rush_income_mult`, `horizon_rounds`, `powers`, the banking regime) applied to it or to the
  hidden-cash interval estimate. The checkpoint estimate is worst case exactly when the opponent is visibly banking:
  from round 6, 2 payouts without an eco send start `banking:<p>`, linear to the worst case at 6
  (checkpoint_banker's round-22 bank: estimate 5512 at true 4498, the lenient model alone 1366).
  Audit 2026-10-21 (`roadmap-audit`): **partial, and the held test fails on main.** Consumers: the planner searches
  with R(t) (`respect_reserve`, the stored lines of `dec-plansearch`; preset `planner` turns `checkpoint_reserve` on);
  the spend decision keeps eco above R(t) and turns an unheld checkpoint into a `FixNeed` (`d50b461`); the
  vulnerability finder judges every checkpoint (`checkpoint_judge`, `a77ee13`). R(t) is 0 by default
  (`SearchConfig.checkpoint_reserve` False). **Regression:** `tests/decision/test_checkpoints.py::
  test_banking_opponent_kills_without_the_reserve_and_not_with_it` (slow, unchanged since `c20c0a8`) fails on main
  `6f6a84d`: with `checkpoint_reserve=1` the bot still dies on shipwreck (`MatchResult(winner=1, reason='lives',
  tick=16868, round=14)`). Not bisected (read-only audit); unverified candidates: the per-checkpoint cap of
  `dec-bound` (half the plan's cost, one round of income) and the cash-model changes since 10-18.
  Status 2026-10-21 (`dec-b2-fix`): **test obsolete, restated; not a reserve bug.** Bisect on main's first-parent
  history: passes at `c20c0a8`, `66c8245`; first failing commit `bf0ade2` (merge of `dec-inside-out`). Cause: that
  branch removed the base script's power reflexes from the decision player by design (DESIGN "The spend decision":
  no powers without the vulnerability finder's reaction policy), and preset `off` runs no thinks, so `search:off` has
  no Tower Boost / Red Hot Spikes against the boosted all-out. Same match on main: the scripted reflexes added back
  alone make `search:off,checkpoint_reserve=1` survive (100 lives); buying the checkpoint need at once without
  them still dies (t16649). R(t) itself works (checkpoint fix needs held and bought). The test is now
  `test_banking_opponent_breaks_the_base_plan_without_the_reserve_and_not_with_it` with the base plan as
  `ScriptedBasePlayer` (preset `off`, the planner's `line_player`): 45 lives left without R(t), 150 with it, $7450
  of checkpoint defence bought by round 13. Open for B2: the decision player's own banking test (with its reaction
  policy, i.e. a preset with the vulnerability finder; a match per run, coordinator's call). One diagnostic match
  (main + this branch, seed 1): `search:default,checkpoint_reserve=1` reaches the round-17 limit with 146 lives, its
  fixes mostly from the vulnerability finder; the run without R(t) was not played, so R(t)'s share is not separated.
- [ ] **B10 Lines and planner** (**retired 2026-11-01**, review §7.8: the searched line and the stored-lines gate are
  replaced by the pro opening book (K=6 purchases) and the profile tracker, `PRO_DATA_TO_DEFAULTS` §3 / §3b; the
  in-match `Planner` stays as the opening player; no more `prolines evaluate` or line searches) (branch `dec-plan`; `lines.py`, `planner.py`; `docs/decision/DESIGN.md` §8).
  **Status 2026-11-01 (branch `pro-openings`):** `prolines build` writes openings (the medoid's first 6 purchases,
  `--opening-k`; no `min_cash`; no eco windows: the `Planner` plays them with its fallback strategy's eco) from rows
  gated to normal rules, no boss rooms and games of 10+ rounds (`--min-rounds`); the loadout table counts the same
  games (`min_n` 10, `split_top_min_n` 3); the two stored-lines tests are skipped; `plans/pro/**` and `loadouts.json`
  to be rebuilt by the coordinator. **Status 2026-11-01 (branch `pro-opening-cash`):** the openings' steps carry
  `min_cash` again (the medoid's recorded `cash_before` capped at 1.5x the price, as the full recorded lines;
  `meta.pro.params.min_cash_cap`; `--no-opening-min-cash` gives the 0 rule): with 0 the default eco spent every
  dollar between purchases and the bot had no cash for a rush fix (`results/pro_paired_threat_2026-11-01.md`
  Reading, cause A); `plans/pro/**` to be rebuilt by the coordinator. Status
  2026-10-18: line format + converter (the meta line reproduces the scripted player's action stream), evaluation
  (adversary checkpoints judged by the vulnerability finder on the belief's cash bound, mirror, eco-greedy; strict
  C++ forks through a process pool), (1+8) search per map, stored lines `decision/plans/park.json` /
  `the_rift.json`, regression gate (`python -m bloonsim.decision.planner gate`), in-match `Planner` (preset
  `planner`: the stored line, R(t) on, re-planning on a failed threat think). Stored lines (small then wide
  search): park 9 broken checkpoints -> 6, the_rift 6 -> 6 (violation 165 -> 158); 8-9 lines/min on 8 workers.
  Not done: no line is feasible (the belief's bound breaks every line near meta from round 12; the two-round
  projection is 2.7x the exact bank, see DESIGN §8.2 for where to tighten it), and B5 has not compared the planned
  player with the meta script. The eco/build line (eco sends, buys,
  upgrades, sells, power uses, with timing) is a searched object; the meta script is only its initial point. Hard
  constraint: no hole against a best-response opponent, now or at any checkpoint (B9, B2). Objective: income and
  board strength against the opponent's best line. Re-planned in the match when the belief or the board changes.
  Done when: the planner returns a line for each competitive map from the meta initial point, a test checks the
  constraint at every step of it, the player re-plans in match, and B5 shows the planned player beating the meta
  script player with a CI that excludes zero. Depends on: B9, B2, B4b; final numbers after A2-A10 (gate).
  Status 2026-10-19 (`dec-bound`, user decision: lenient, tunable bounds; more eco is preferable, early leaks are
  fine): the judge uses the opponent cash model (`EvalConfig.cash_source="model"`, preset `lenient`, judged at the
  checkpoint) and the per-round leak table of `decision/bounds.json`; the score ranks eco advantage above lives lost
  within the tolerance; a harness fix (the belief was one decision stale at a checkpoint) removed a projected round
  gap from every "at the checkpoint" bound. Re-searched (same seeds): the_rift's stored line is **feasible** (0
  broken, eco advantage +267), park's breaks 2 checkpoints (r13 by 5 lives, r20 by 1; violation 4; eco -765); meta
  under the new rules: park 4 broken, the_rift 6. Against the old two-round worst case every line still breaks 8-9
  (DESIGN §9.5). Open: park feasible; B5 comparison with the meta script; R(t) in the search (the lines are searched
  plain); bounds tuned from recorded Assault matches (FEATURE_QUEUE §4).
  Status 2026-10-19 (`dec-fixes`, REVIEW_CORRECTNESS B1): **the_rift is not feasible.** Its "0 broken" rested on
  three checkpoints whose vulnerability report ran out of budget (9-15 of 16 plans judged) and read as held. With
  complete reports (every plan's no-reaction fork first; an incomplete report is never held) the stored lines judge:
  under the recorded `vuln_forks` 32 park 3 broken, the_rift 6 (4 of them unresolved: risky armed set not forked);
  with a budget large enough to finish every checkpoint (128 forks; 256 gives the same) park 2 broken (r13, r20: as
  recorded) and the_rift **1 broken (r10: 19 lives against a tolerance of 18, `7xLeadSpaced1+r` boosted, armed
  Boost + Strong)**, DESIGN §9.5. With every fix and the merged `dec-trigger` / `dec-cashfix` (0ec1e87, 128
  forks, complete) park breaks 3 (r13, r18, r20) and the_rift 4 (r10, r18, r20, r22). Open: re-search both lines
  with complete reports (`vuln_forks` 128); the gate's regression check fails until then.
  Status 2026-10-19 (`dec-plansearch`): `EvalConfig.vuln_forks` 128 by default (smallest complete budget: 64 leaves
  the_rift r10 exhausted, 192 = 128); the gate also fails on an incomplete checkpoint. Re-searched (seed 1, narrow
  6x8 then wide 8x8, one start tick) with and without R(t); stored the R(t) lines (better key on both maps): park 2
  broken (r12, r13) / violation 2 / eco -1210 (plain search: 2 / 4 / -1361), the_rift 2 (r20, r22) / 2 / -673
  (plain: 4 / 9 / +278); every checkpoint complete. Not feasible yet. offside / shipwreck / hydro_dam not searched
  (stopped under docs/AGENT_RULES.md; meta there: 6-7 broken). Open: judge with the live start offsets
  ("0,6,18,36") in `EvalConfig` after a budget measurement, then re-search; longer wide searches (still improving at
  generation 6-7); the other three maps, one at a time; income with / without R(t) of the stored lines (DESIGN §9.5).
  Audit 2026-10-21 (`roadmap-audit`): **stays partial; one coordinator evaluation and one criterion change.** Met:
  the constraint is checked at every checkpoint of a stored line (`tests/decision/test_planner.py::
  test_stored_lines_pass_the_regression_gate`, slow; `test_incomplete_checkpoint_is_not_held`). Open: lines exist for
  park and the_rift only (`decision/plans/`; offside, shipwreck, hydro_dam fall back to meta) and neither is
  feasible (2 broken each); "the player re-plans in match" no longer holds: `Planner.on_unsafe` was removed on
  2026-10-19 (`d50b461`, the spend decision buys the fixes, the line is a prior); **the B5 comparison of the planned
  player with the meta script was never run (coordinator evaluation).** Proposed: replace "re-plans in match" by "the
  spend decision closes every hole the line leaves (`FixNeed`)", or move in-match re-planning to D4 (G4 stage 3).
- [x] **B11 The always-on decision player** (integration; branches `dec-kill` for the kill-check wiring and
  `dec-plan` for in-match re-planning). Every decision tick runs belief, kill finder, vulnerability finder and the
  planner step, in that priority (kill, then close a hole, then the line); budgets counted in forks; results apply
  after a modelled latency so decisions do not depend on wall time (as `decision/player.py` `latency_ticks` does
  today). The scripted reflex layer leaves the decision path. Done when: the player no longer takes decisions from
  `ScriptedPlayer`, every tick logs which of the three fired and why, and the FEATURE_QUEUE §3 analysis table can
  show its outputs without extra simulation. Depends on: B8, B9, B10.
  Status 2026-10-19 (`dec-react`): event-driven part of the cadence. An opponent rush seen on our track starts both
  thinks on that decision instead of the 3-4 s timers (vulnerability re-check first, then the kill think on the cash
  bound lowered by the send; `fork_priority="auto"` rush rule); a kill found then is a counter-rush, sent on a later
  decision once the field verdict is held or a survival re-check leaves at least `counter_rush_min_lives` (20) on
  every judged plan (never while we would die or a fork is unresolved; also for a periodic kill found in that
  window), logged "counter-rush after opponent send at tick T (... lives left, margin 20)"; every event is recorded in
  `SearchPlayer.rush_events` (ticks, cash bound before / after, think wall ms; `tools/bench_rush.py`). Still
  timer-driven: the thinks between events, the checkpoints; still scripted: eco and builds between thinks.
  Status 2026-10-19 (`dec-reuse`): verdict reuse across decision ticks (`decision/verdicts.py`, `verdict_cache`,
  preset `anytime`, DESIGN §1 "Verdict cache and the anytime loop"). Every kill / threat fork verdict is kept with a
  dependency signature from the Observation and the belief (hard fields drop it, soft ones are re-validated), and an
  anytime loop spends `tick_forks` (2) forks per decision on the threat head, a robust kill, unverified plans and the
  stalest verdicts; a robust kill it finds is sent like a think's, a hole it finds pulls the threat think forward; the
  3-4 s thinks stay as the fallback and seed the cache. Measured on the B3 boards (identical on 0 and 8 workers):
  the kill head is at most one decision old on 88-95 % of the decisions where a kill question is open, the threat
  head on 86-90 %; the misses are hard changes (a verdict of the new state is usable one decision later), so the
  95 % target holds only where hard changes touch < 5 % of decisions. In a park match against
  `meta` to round 22 (identical on 0 and 8 workers): 88.3 % (kill) and 88.6 % (threat) within one decision, 2.00
  forks per decision, no robust kill read from the cache that a fresh fork disagreed with (4 of 732 kill verdicts
  differ, all held vs fragile), 64 of 1 189 threat verdicts differ (12 of them heads at age 6). Cached-vs-fresh
  check on the boards: kill verdicts match (1 of 811 differs); 6-13 % of the threat verdicts read differ from a fresh fork (most of them
  verdicts not re-validated for 18-190 ticks, a few at age 6), and the cause is measured, not a
  missing field: the same plan forked from the same state with its start 6-36 ticks later flips 14-33 % of the
  verdicts (`bench_verdicts.py sensitivity`), so a verdict is a function of the rush's start tick. Open: judge a
  threat over a few start offsets (the opponent picks the tick) to make verdicts stable across decisions; the
  per-decision overhead (belief clone, lattices: ~20 ms in Python) before 2 forks per 0.1 s fit real time; off by
  default (`verdict_cache`) until B5 compares it.
  Status 2026-10-19 (`dec-spend`, DIAG_BR fix 6): counter-rush race. A pending counter-rush whose survive re-check
  fails is sent when the kill's fork kills the opponent at K < D - 60 ticks (D: our earliest death in the survive
  forks; break ticks as lower bounds, re-forks without tolerance cut at K + margin, at most 16, once per counter-rush),
  logged "counter-rush race: they die at K, we die at D"; K >= D - margin or anything unresolved keeps the no-send
  rule. Planted boards: sent at 150 undefended lives (K 1931 vs D >= 2009), not sent at 8-60 lives (D < K).
  Status 2026-10-19 (`dec-inside-out`): the player is turned inside out (DESIGN "The spend decision"). One spend
  decision makes every purchase from the finders' reports: reactions, the fix need (held until its latest safe
  moment, `needed_by - fix_lead_ticks`, dropped when a later report holds), kill orders, the save-for-kill hold
  (kill curve K(C) over 1..2 payouts, only while the vulnerability report clears the hold), the line step, eco only
  without a hold and above R(t); every decision with a purchase or hold is in `spend_trace` with its reason.
  `ScriptedPlayer` is actuation only for the search player (no scripted rushes, power reflexes, alert or eco gate);
  `ScriptedBasePlayer` keeps the base-script order for `br` and the planner's line player (yardstick unchanged).
  Legacy searches, `br:legacy`, legacy presets, `Planner.on_unsafe` removed. Unit tests only (planted boards);
  open: the wave evaluation vs `br` (does save-for-fix move the "fix unaffordable" class), the threat cadence
  (still the 4 s / 3 s timers plus events), `checkpoint_reserve` off by default (R(t) = 0 unless on).
  Status 2026-10-21 (G2, branches `act-*`, `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md` "G2 status"): the
  logging half of the "done when" is met. Every decision writes a `DecisionRecord` (which finders ran, the typed
  `MacroAction` candidates with their gate verdicts, the choice, behaviour / compute / opponent-model / engine hashes)
  and every fork a `ForkRecord` (`decision/declog.py`, `--log-dir`); `tools/replay_decisions.py` replays a log
  byte-equal on 0 and 8 workers and `tools/analysis_table.py` prints the FEATURE_QUEUE §3 table from the log with no
  extra simulation. The spend decision chooses through `decision/actions.py` (`PriorityArbiter`), behaviour is a data
  object (`decision/behaviours/default.json`), harness and live loop build one `Decider`. Still open for the tick:
  the think overhead (9-27 ms p50 on the B3 boards with 8 workers, `docs/decision/results/bench_decision_8w_quiet.md`) and the
  verdict vote (`rng_samples` = 5 in the `pool` preset, 1 by default until the wave evaluation).
  Audit 2026-10-21 (`roadmap-audit`): **done as written.** (1) No decision from `ScriptedPlayer`: since
  `d50b461` / merge `bf0ade2` it is actuation only for the search player (no scripted rushes, power reflexes, alert
  or eco gate; the base strategy is only the line prior; `ScriptedBasePlayer` keeps the script for `br` and the
  line player). (2) Every decision logs which finders ran, the gated candidates and why the choice was made
  (`e0980cf` act-log, `70ff179` act-candidates; `tests/decision/test_declog.py` 11 passed on `6f6a84d`). (3) The
  FEATURE_QUEUE §3 table from the log with no extra simulation (`tools/analysis_table.py`, `1e92495`). Not in the
  done-when and still open (the coordinator may want them as a new clause): the per-tick cadence (thinks on the
  3-4 s timers plus rush events; the anytime loop `verdict_cache` off by default), the think overhead (accepted
  2026-10-21) and the verdict vote default.
- [x] **B5 Evaluation against best response** (subject changed: was stochastic evaluation of scripted
  configurations; branch `dec-eval`; `bloonsim/eval/`, `tools/evaluate.py`). Opponents: best-response searchers (the
  B8-B10 machinery aimed at the evaluated player), exploiters (D3); the scripted pool only as a smoke test.
  Randomisation: map, side, seeds, decision jitter, reaction delay, belief noise. Statistics: Wilson intervals, Elo
  with CIs, SPRT stopping, an exploitability summary (the best exploiter's win rate). Done when: one command reports
  Elo ± 95 % CI per map and side and the exploitability summary, stops by SPRT, and the tables in
  `docs/decision/DESIGN.md` §5 are replaced by its output. Depends on: nothing to start; B11 to evaluate the full
  player; D6 makes it cheaper.
  **Harness landed 2026-10-18** (`bloonsim/eval/`, `tools/evaluate.py`, tests `tests/decision/test_evaluate.py`):
  any bot spec (scripted, `search[:preset]`, a `module:function` factory) against `br` (best-response rusher: an
  eco line plus the B8 kill finder aimed at the bot's board; `br:legacy` = the old kill check, `br:greedy` = a
  no-simulation fallback stub), `exploiters[:name]` (`bloonsim/eval/exploiters.json`), scripted strategies (smoke)
  or `replay:` (interface stub); per-game seeds, decision period / phase / reaction delay draws per player, optional
  `network_latency_s`, complete map x side blocks on the strict C++ pool with native observations; Wilson and Elo
  95 % intervals per map and side, SPRT at batch boundaries, bot death and leak distributions, exploitability summary
  (best-response win rate, predicted and realised kills, first predicted kill round, killing rush families);
  ablation mode (`--ablate "vuln_finder=0;kill_finder=0"`: the same games per variant, paired W-D-L, pair Elo, SPRT
  on the pairs); markdown + JSON. DESIGN §5 now holds its output. Still open: belief noise is not randomised (needs a
  B4b hook); reaction delay and decision period are drawn once per match (the pool stamps a player's actions with one
  delay); the sim has no lagging view of the opponent field, so observation latency cannot be sampled; the best
  response is one fixed finder configuration (not a search over exploiters, D3); a decision-player game costs
  5-15 min of one core, so the first runs are 20 games per arm and their intervals are wide; human replay opponents
  wait for D5.
  **2026-10-19 (`dec-bank`): the harness default is the memory view** (`EvalConfig.visibility = "memory"`, both
  players: the opponent's cash, income and send queue as the live memory feed shows them; `tools/evaluate.py` /
  `diagnose_*.py --visibility memory|hidden|full`, `arena.MatchJob.visibility`), stamped in every summary and game
  record. Every result before this date is a hidden-view result and is not comparable with the next wave's numbers.
  The planner's trajectories (stored-lines gate) still play hidden.
  Audit 2026-10-21 (`roadmap-audit`): **done as written** (`df4c299`, `013a848`, `9504b45`, `6abd85d`; act-eval
  `1e92495` adds version stamps). One command (`tools/evaluate.py`) reports Wilson and Elo 95 % intervals per map and
  side (`eval/harness.py` `summarize`: `cells`, `sides`), the exploitability summary, and stops by SPRT at batch
  boundaries (`sprt_stop`); DESIGN §5 holds its output. Not in the done-when and still open: belief noise and
  observation latency are not randomised, reaction delay and decision period are drawn once per match, the best
  response is one fixed finder configuration (exploiter search is D3), human replay opponents wait for D5 / D9.
- [x] **B1 Horizon from bloon speed** (`a5a354b`, `c82bde5`, tests in `tests/decision/test_decision_horizon.py`;
  review 2 §2.1). `decision/search.py` `_breaks` read only `dead` and `lives_lost`, so a fork that ended before the
  rush resolved counted as held (threat) or not lethal (kill). Fixed: horizon from the slowest rush bloon's remaining
  path plus children, an explicit "unresolved" verdict, stop when every rush bloon and child is gone. Caveat: an
  unresolved fork fails instead of escalating (over-defends on boards that slow blimps); B8 and B9 escalate.
  Status 2026-10-18 (merged from `dec-kill`): B7 and B8 landed: `decision/rushes.py` (every affordable composition,
  spacing, Bloon Boost; up to 960 plans cut to 256) and `decision/killfinder.py` (strict C++ forks, kill / held /
  unresolved, robust vs Tower Boost + Red Hot Spikes + sell-and-upgrade; `kill_trace` per plan), on by default
  (`SearchConfig.kill_finder`, preset `legacy_kill` keeps the old path). Measured: a 30 s fork costs 22-37 ms at
  round 13 and 50-113 ms at round 22 on one busy core, so the kill search runs asynchronously every 3 s with a budget
  of 24 forks / 60k ticks; `docs/decision/DESIGN.md` "Kill finder". B3's reaction side for the threat check is `dec-vuln`.
- [x] **B4a No privileged reads** (`c82bde5`, `e0f849e`: `opponent_lives` defaults to EXACT (verify in-game),
  opponent power trackers derived from observed activations, goldens regenerated for the config change only).
  Nothing under `bloonsim/decision/` reads match state outside the Observation; a test with the opponent fields
  hidden runs. `VisibilityConfig` still to be reconciled with the real client (`FEATURE_QUEUE.md` §2, E1).
  2026-10-18 (`dec-obs-events`): B3's reaction trigger and the ledger model still read `SEND_STARTED` from the match;
  now `Observation.own_field_sends` (the opponent's waves on our track, first-spawn tick; Python and `fs_obs.cpp`
  builders equal) feeds them, the forker times waves by their first spawn at the same decision ticks (B3 acceptance:
  identical reaction ticks), and B4a is enforced by a static audit plus a headless match with a guarded match handle
  (only `belief_from_match` / `audit_from_match` may read it). `docs/decision/DESIGN.md` §3.
- **B6 Priced insurance instead of a lives tolerance: retired 2026-10-18.** The tolerance goes in B9; whether a leak
  is acceptable is decided by B10's best-response constraint, not by P(rush) x cost(rush) with a hand-set prior.
  Opponent priors (D5) order the search; they do not license a leak.

## Phase C: C++ engine, exact to the game and fast

Status (2026-10-18, main `6e34d7f`): essentially complete. Every tower and tier whose spec compiles runs natively
and is bit-identical to the Python spec: 19 of the 22 loadout towers compile at all 91 upgrade sequences
(`tests/fast/sweep_verdicts.json`), and every compiling sequence is swept digest-equal every tick
(`tools/sweep_towers.py`, `PERFORMANCE.md` §9.9-9.13). Remaining refusals (that tick runs on Python, or the training
entry point refuses up front): the Cobra's player-level counters (BloonAdjustment, BoostReducer, PlayerDamage; Cobra
compiles 5 / 91), Heli x/4 (`aircraft: task:ChangeSubtaskEnabled`, RedeployTower is `binary_only` in the reference;
70 / 91), Engineer 4/x (the Bloon Trap's RBEProjectile > Collectable money; 70 / 91), the sale of a tower with a
pending RandomFire (a Sniper x/4 with its Supply Drop alive) and a RoundSellPriceModifier sale (`e6b3dbd`), and an
upgrade of a Temple's crosspath after its sacrifice (`removed_slots`, §9.9; the Temple-near-status-towers precheck
was dropped with the shared GoneTower of `cpp-air2`). Every power with a weapon is native (§9.10; only weapon-less
cards such as BLANK are refused). The meta loadout runs 100 % native in the CI streams on all six maps
(`tools/diff_streams.py`, fast and slow presets), and a strict pool run of 12 matches with Tower Boost
(`tools/train_smoke.py --matches 12 --workers 6 --check-digests --tower-powers`) exits 0 with Python re-runs
digest-equal. Infrastructure: process pool with hard failure (`bloonsim/match/pool.py`, §10.10), native state hash
(`MatchOutcome.state_hash`), CI engine-diff streams with an allowlist (`tests/ci`, `tests/ci/known_fallbacks.json`,
§12.1), pinned toolchain with stale-build refusal (`bloonsim/cpp/TOOLCHAIN.json`, §12.2), the all-tower sweep and
its committed verdict table. The one approved engine-rule change of the phase: Red Hot Spikes hits camo (`a21011e`).
Speed (branch `cpp-perf`, §10.9, about to merge; one core, both fields, no players): round-5 boards 236k-410k
ticks/s, round 12 227k-263k, round 20 91k-105k, round 30 33k-39k, `dense` 57.5k, against the Python engine's
300-1,400 ticks/s on the same boards. Decided: exact to the game; the Python engine is the spec; no libm work;
float32 semantics kept exactly, no fixed point, no SoA, no more `_ccore` hot-loop kernels.
Audit 2026-10-21 (branch `roadmap-audit`, main `6f6a84d`): `cpp-perf` (C4a, `fca035b`..`d175e85`) and `cpp-perf2`
(merge `319989b`) are on main, as are `sim-c8-*` and `sim-c9-*`. Done: C1-C3, C5-C9. C4 stays partial with a
criterion change proposed (its 100k target was re-decided under C9). Speeds of record: `PERFORMANCE` §10.16.

- [x] **C1 Freeze a semantics snapshot.** Branch pointer `semantics-v1`; the rule (moves only when a trace-verified
  engine change lands, every engine commit gated on `tests/fast`) is in `PERFORMANCE.md` §9 item 1 with each move
  (latest: Red Hot Spikes camo, `a21011e`); `tools/ci_local.py` runs `tests/fast`.
  Audit 2026-10-21 (`roadmap-audit`): still done. The pointer is now at `1305318` ([p-pursuit], [p-wave]), after
  `450b757` (A0) and `286bc6f` (session S). `PERFORMANCE.md` §9 item 1 lists moves only up to `450b757`; the two later
  moves are recorded in `CONFORMANCE.md` and in A0 / A14 above (doc gap, not an engine gap).
- [x] **C2 Per-tower native set.** `bridge.NATIVE_TOWER_TYPES` (cpp-core `05e801f` and the package merges) replaced
  the global flag; the pool and the training entry point refuse a loadout with an unported tower up front
  (`fast.training_check`). Ported towers are digest-equal in `tests/fast` and the sweep.
- [x] **C3 Native actions and stop conditions.** Place, upgrade, sell, targeting, ability, collections with
  validation and native stop conditions (package 0b, `cpp-actions`, merge `8a3747b`; §9.5); a refused action names
  itself (`bridge.due_action_reason`, `e6b3dbd`).
- [~] **C4 Runtime layout and hot loops** (branch `cpp-perf`, §10.9: lazy projectile dicts, in-place spawns, cell
  jumping and range pruning in the scans, scratch leases; ABI 17, no result changed). Done when: 100k ticks/s on a
  busy field (bench zoo with meta loadouts: 79.2k on the branch; round-20 meta boards 91k-105k) with digests
  unchanged, and the branch is merged. Depends on: C2.
  Audit 2026-10-21 (`roadmap-audit`): **merged and digest-equal; the 100k clause is not met; criterion change
  proposed.** `cpp-perf` and `cpp-perf2` (`319989b`, §10.13) and C9 wave 1 (`b414472`, `9637679`) are on main with
  digests unchanged. After them (§10.16, one core): zoo 88.6k, `dense` 88.8k, round-20 meta boards 91k-105k, round-30
  53.9k-59.2k ticks/s. So 100k on a busy field is not reached. The user re-decided the speed target on 2026-10-20
  (G1 (b), C9: >= 90k at round 20 and >= 50k at round 30, both met, and >= 15 matches/s to round 30 on 16 workers,
  measured at 22.0). Proposed: close C4 at C9's re-decided criterion (the same speed decision covers both items).
- [x] **C5 Process parallelism, no silent fallback.** `bloonsim/match/pool.py` `run_matches`; `PoolError` on any
  Python tick, crash or failed check; near-linear to 4 workers, 6.4 matches/s with players and 72 replay matches/s
  on 16 workers (round-8 matches, §10.10).
- [x] **C6 Differential tests on bot-generated streams.** `tools/diff_streams.py` streams in `tests/ci` with the
  allowlist (§12.1); the pool re-runs 1 % of matches on Python (`check_fraction=0.01`).
  Audit 2026-10-21 (`roadmap-audit`): still done. The 1 % sample is a parameter: `run_matches` and
  `EvalConfig.check_fraction` default to 0.0, so the G4 training runner has to pass 0.01 (`PERFORMANCE` §9 items
  6-7: "waits for the training loop").
- [x] **C7 Pinned C++ toolchain.** `bloonsim/cpp/TOOLCHAIN.json`, stamped into `_cfull.BUILD_INFO`; a stale or
  mismatched build is a `FallbackReason("extension", ...)`; this machine is the reference platform (§12.2).
  Audit 2026-10-21 (`roadmap-audit`): still done. A fresh `tools/build_core.py --only full` in this worktree printed
  `pin ok` (Apple clang 17, Python 3.14.6, numpy 2.5.3), `FMA check ok`, ABI 17.
- [x] **C8 Remaining refusals** (2026-10-20, `docs/simulator/C8_C9_PLAN_2026-10-19.md` §3; branches `sim-c8-sales`
  `e70909c`, `sim-c8-towers` `fe2c4e3`). Native: the Temple crosspath upgrade after a sacrifice (`removed_slots`),
  Engineer 4/x Bloon Trap cash (Engineer 91 / 91, incl. a sold Engineer's trap), the Sniper x/4 sale with a Supply
  Drop alive (was already native; stale docs fixed). Refused on purpose, designs and sizes on file (`PERFORMANCE`
  §9.14): Heli x/4 (`ChangeSubtaskEnabled`, LivesRange collectables, ~350 lines, ABI bump), Cobra 2/x+ (player-level
  counters, ~500 lines, ABI bump), a sale under a non-zero `RoundSellPriceModifier` (the data says 0.0: a data-value
  test pins it), weapon-less power cards. None of the refused towers is in any loadout the bot, the planner, the
  exploiter pool or the scripted strategies use.
- [x] **C9 Round-30 boards: closed 2026-10-20 at the re-decided criterion** (user: "you might need to improve it later
  but it's good enough"; `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md` "G1 status"; a later speed wave is opened only
  if a training measurement shows the engine is the limit). Wave 1 (`sim-c9-alloc` §10.14, `sim-c9-scan` §10.15: lazy compaction, per-weapon cell lists with the
  inside-cell range skip, allocation removal) is merged, digests unchanged: park 49.1k -> 53.9k, mine 53.3k -> 59.2k,
  interchange 51.1k -> 56.4k ticks/s at round 30; `dense` 81k -> 89k; zoo 84k -> 89k. The profile (`C8_C9_PLAN` §2.1)
  shows 100k at round 30 is not reachable with the recorded items. Done when (new): every meta board at round 20
  >= 90k and at round 30 >= 50k on one core with digests unchanged (met), and `tools/train_smoke.py` on the merged
  engine records >= 15 matches/s to round 30 on 16 workers in `PERFORMANCE` (the coordinator's one measurement).
  Deferred until a training measurement shows the engine, not the players, is the limit: the incremental grid that
  also drops dead rows from every per-row pass, and the one-field fork for the finders. Depends on: C4.

## Phase D: learning (data pipeline, league, policy-guided search, native observation path)

Status 2026-10-21: Phase D is goal **G4** of `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`; its programme (stages
0-6, validating experiments, stop rules) is `docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md` §3 and the branch list is
its §4 (`train-*`). Order: G1 (Phase A, C8 / C9) and G3 (Phase E) first, then G4. Dispositions from that doc: D1
retired (its content is stage 2's ordering surrogate); D3 is stage 4; D4 is stage 3 with a changed subject; D5, D6,
D9, D10 kept; D11 and D12 added. Stage 0 (instrumentation) landed with G2 (`act-*`): decision and fork logs, the
position dataset and the pool-level batch forker, the champion registry.
The data pipeline (`data-replays`, D5) and the native observation path (`cpp-obs`, D6) are in; the rest
is not started. Audit 2026-10-21 (branch `roadmap-audit`, main `6f6a84d`; table in
`docs/review/ROADMAP_AUDIT_2026-10-21.md`): done D6; partial D5, D10, D12 (stage 0 only); not started D3, D4, D9,
D11 (`train-human` exists with no commits; no other `train-*` branch). D10's open clause needs a coordinator
evaluation (paired B5).
Status 2026-10-25 (coordinator; D3 / D4 / D11 / D12): stages 2, 3 and 5 ran on 2026-10-24/25 with null results.
Stage 2 (`docs/training/results/stage2_counters.md`): counter-table coverage 91 % (target 95 %), the plan prior saves
1.4 / 3.4 % of forks (bar 30 %), `c1` vs champion 0 pair Elo +12 [-50, +73] over 120 pairs, champion unchanged.
Stage 3 (`stage3_value.md`): holdout Brier 0.29 -> 0.20, but the policy's held-out branch ranking is at chance
(Kendall tau-b -0.007 [-0.088, +0.078]); its three paired evaluations were stopped unfinished on the user's call.
Stage 5 (`stage5_optype.md`): classifier `t1` separates farmer from rusher (96 % at round 13) but the six-way type is
36 %; no paired evaluation. Stage 4 generation 1 was not run. No further training until the base comes from pro data
(G5 of `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`; Decisions log 2026-10-25).
The runner exists (C5): `run_matches(jobs, workers)` with `MatchJob` = a `MatchConfig` plus two
`PlayerSpec`s or a recorded action stream, outcomes in job order independent of the worker count, strict C++ with
`PoolError` on any Python tick, a 1 % Python digest sample, `tools/train_smoke.py` for matches/s (§10.10).

**Native observation path (D6, branch `cpp-obs`).** Players' observations come from C++: `Rollout.observe` ->
`Sim.observation` (`bloonsim/cpp/full/fs_obs.cpp`) builds the existing `Observation` dataclasses on the live state,
visibility-filtered, without a state export (~12 µs per decision against ~360 µs for export + Python builder);
`Rollout.outcome` / `Sim.outcome` read lives, cash, income, round and result for rewards without an export. The pool
(`MatchJob.native_obs`, default on) and `runner.drive_rollout` use it; equality with the Python builder is the gate
(`tests/fast/test_observation_native.py`). A scripted match is no longer dominated by observation building: the
engine step and the scripted player's own `act` now share most of the time (PERFORMANCE.md §10.12). `Match.observe`
keeps the Python builder (a `Match` holds its state in Python between steps).

- [~] **D5 Replays as data** (subject widened; branch `data-replays`). A dataset from the recorder traces (and Battles
  TV replay dumps once one parses, `docs/ground_truth/RUNBOOK.md` §8): send-timing distributions, rush events with
  the defender's reaction delays, opening books per map, opponent priors (how much cash opponents put into rushes,
  and when). Validated by replaying the spectator traces in the sim (the diff's spectator mode). Done when: the
  builder produces the four outputs from the traces in `game_data/traces/`, every extracted rush event replays in the
  sim with its recorded outcome, and the outputs are versioned files B4b, B10 and D4 can read. Depends on: A1
  traces; a parsed replay dump for volume.
  Status 2026-10-18 (merged from `data-replays`): pipeline done (`bloonsim/trace/dataset.py`, `dataset_tables.py`,
  `tools/build_dataset.py`; `docs/decision/DESIGN.md` §7; recording guide `docs/ground_truth/RUNBOOK.md` §10):
  match records, send timing, rush events with the defender's response and reaction delay, openings, powers, eco,
  farms, and priors (`OpponentPriors.p_rush`, rush size, reaction delay, opening clusters), validated by a
  spectator-mode replay of the stored inputs. Data: 3 Battles TV matches (2 default rules, 1 Speed Bananza), no
  Assault / Boosts Only match, so the numbers are plumbing, not evidence. Needs about 10 default-rules matches per
  competitive map and private Assault / Boosts Only matches (user, RUNBOOK §10). Nothing in `bloonsim/decision/`
  reads the priors yet.
  Status 2026-10-31: the volume is there. 285 pro matches (replay files from the headless harvest, E9; `Arena/Default`
  168, `Arena/FreePowerups_BoostsOnly` 106) in `game_data/datasets/real_matches` (`pro_tables.json`, pro by arena
  room); replay-file reconstruction fidelity 60 % through round 25 (`docs/decision/PRO_YARDSTICK_2026-10-30.md`).
  The defaults tools are being moved from the rank gate to the room gate (branch `pro-rooms-defaults`).
  Audit 2026-10-21 (`roadmap-audit`): **stays partial.** Met: the builder writes the four outputs plus priors as
  versioned files (`tools/build_dataset.py`; `tests/trace_real/test_dataset_real.py`, slow). Now read by: the kill
  finder's defender reaction delay (`SearchPlayer.priors` through `Decider.opponent_model.priors`,
  `killfinder.defender_delay`, `test_robust.py::test_fastest_reaction_delay_rule`) and `python -m
  bloonsim.decision.bounds fit` (from `priors.json`), so "nothing reads the priors" is out of date. Missing: "every
  extracted rush event replays in the sim with its recorded outcome": only the park inputs' first 3000 ticks are
  replayed (`test_park_stored_inputs_replay_in_spectator_mode`), not each rush event; the data are still 3 Battles TV
  matches, none Assault / Boosts Only (session P was a ClassicRules private match).
  Status 2026-10-25 (`pro-extract`, `5791e06`; design `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §1, §2.2):
  the extractor (`bloonsim/trace/dataset.py`, extractor / schema v2) carries `cash_before` / `income_before` on every
  action and joins each player's top-100 rank from the auto-recorder's sidecar `<trace>.meta.json` / session log
  (`read_session_log`); `bloonsim/trace/dataset_tables.py` (tables v2) writes the `placements` and `sequences` tables;
  `tools/build_dataset.py` writes `pro_tables.json` / `pro_priors.json` filtered to rank <= 100 (`--rank-max`) and
  `--check` reports ranked / unranked matches. No ranked match exists yet, so the pro tables are empty.
- [x] **D6 Native observation and reward path** (merged from `cpp-obs`, §10.12). `Sim.observation` builds the
  Observation on the live C++ state (~12 µs per decision, 30x the export + Python builder), `Sim.outcome` the reward
  fields; field-by-field equality with the Python builder on meta mirrors, all zoos and random streams
  (`tests/fast/test_observation_native.py`). Pooled round-8 matches with scripted players: 3.3 -> 21.7 matches/s on
  one -> 16 workers (32 matches/s steady state), against 0.4 / 3.1 with the Python builder. What remains in Python is
  the scripted player's own `act` (about 40 %), not observation building.
- [~] **D9 Human positions as a test set.** From D5: positions just before a human rush (lethal or held) and before
  a human leak. The bot's kill and vulnerability verdicts are compared with what happened, and the recorded human
  reaction delays become the reaction-delay model of the opponent in B8. Done when: the test set is in the repo, B8
  and B9 agree with the replayed outcome on every position the sim reproduces, and the disagreements are listed with
  their cause. Depends on: D5, B8, B9.
  Status 2026-10-31: **built and run on 285 pro matches** (`tools/pro_positions.py build / score`, `docs/decision/
  PRO_YARDSTICK_2026-10-30.md` §9): 9547 positions, 5439 reproduced by the sim (57 %); on 200 scored: kill finder
  lethal precision 0.20 / recall 1.0 (every false kill is a rush the human answered), leak precision 0.62 / recall
  0.89; vulnerability finder with reactions precision 0.89 / recall 0.44. The test set lives in the dataset
  (`positions/pro.jsonl`, not in the repo); disagreements are listed with causes. Still open: the 43 % the sim does
  not reproduce (late game, farm cash, Play With Fire), the low vulnerability recall on early small leaks.
  Audit 2026-10-21 (`roadmap-audit`): **not started on main.** No test set or builder (branch `train-human`
  exists with no commits beyond main). Related tooling that a builder can reuse: the E5 prediction diff
  (`bloonsim/live/predict.py`, `tests/live/test_predict.py`: field verdicts against a recorded trace, rush
  coverage).
  Status 2026-10-30 (`pro-yardstick`; `docs/decision/PRO_YARDSTICK_2026-10-30.md`): the yardstick on real pro
  matches. `tools/pro_positions.py build` takes every pro-room record (12 Battles TV replay files) to positions
  before each rush and leak and at sampled place / upgrade decisions, rebuilt by a forward replay of both players'
  stored inputs and checked against the record's cash / lives samples (130 of 425 high fidelity: 86 % in rounds 0-4,
  none after round 25; every simulated match ends early by lives, the send queue and the replay's tower references
  the first divergences); `score` runs the kill finder, the vulnerability finder and the SearchPlayer (champion 0) on
  them (28 s on 4 workers). First numbers: one false kill in 51 rushes (no high-fidelity recorded death:
  lethal recall not measurable yet); vulnerability recall 0.42 with the bot's reactions vs 0.67 without (the reaction
  catalogue holds rushes the pros leaked to); the SearchPlayer's line restarts at step 0 mid-match (same tower type at
  3 of 18 placements, never an upgrade). Open: reconstruction fidelity past round 10, the line per loadout and its
  progress from the board, the human's reaction in the fork.
- [~] **D10 Tower placements tuned correctly** (user request 2026-10-19, `docs/backlog/FEATURE_QUEUE.md` §5).
  Placements are "extremely important in high level play due to tower specific behaviors such as piercing bloons
  into the direction of the track in parallel". Today's spots are a path-coverage heuristic (`maps_ai/spots.py`
  book). Spots are to be scored by simulated damage per tower type, upgrade path and targeting mode against the
  sends that matter (projectile geometry from the real engine, not a range circle), searched by the planner as
  positions (not only book slots), and checked against the recorded human placements (D5) per map / side. Done
  when: searched spots beat the book spots in the paired B5 evaluation on every competitive map and match or beat
  the pro placements on the recorded games. Depends on: C4, B10; D5 for the pro reference.
  Status 2026-10-19 (branch `place-sim`): v1 scorer `bloonsim/maps_ai/simscore.py` (one tower on an empty field
  vs fixed probe sends on the C++ engine, ~4 ms per fork; `docs/strategy/PLACEMENT_SIMSCORE_2026-10-19.md`). The
  book Bloonchipper spot is never the simulated best on the 5 competitive maps (mean gain +0.11; park ranks it
  11/13). The wizard book spots are within ~0.03 on half the rows. Planted pierce case: at equal coverage the
  parallel spot's lead grows from +0.02 (pierce 1) to +0.20 (pierce 5). Opt-in `book build --simscore` writes
  `book_sim.json`; nothing reads it by default. v2 (same day): the line's earlier towers stand in the probe, a
  natural-wave probe (50 %), 8 px grid candidates, a targeting search per spot (mode stored in `book_sim.json`),
  camo / lead probes. Chip1's book spot is behind on 19/20 rows (mean +0.17 / +0.12; Strong beats First on all
  0-0 rows, +0.075 from the mode alone); wiz1-3 within ~0.02. Open: players applying the targeting mode, planner
  position mutations, the paired B5 evaluation.
  Audit 2026-10-21 (`roadmap-audit`): **partial (marked `[~]`).** Since `act-behaviour` (`137ea8b`) the
  `book_sim.json` spots and their targeting modes reach play through the `spot_rank` hook (`spot_rank.book =
  "simscore"`, `targeting` true: `behaviours/test_alt.json`); the default behaviour keeps `book`. Open: planner
  position mutations (spots searched as positions, not book slots); **the paired B5 evaluation of searched vs book
  spots on every competitive map was never run (coordinator evaluation)**; the pro-placement comparison needs D5
  Assault data.
  Status 2026-10-25 (branches `pro-book`, `pro-loadout`, `pro-priors`, `pro-validate`, `pro-lines`; design
  `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`): the pipeline from pro play to defaults is built, nothing is
  built from data yet. Pro spot book `bloonsim/maps_ai/probook.py` (`book build --pro` -> `book_pro.json`, read with
  `spot_rank.book = "pro"`); per-map loadout table `bloonsim/decision/loadouts.py` / `loadouts.json` (player spec
  `loadout=map`; the committed table is the empty build); pro lines `bloonsim/decision/prolines.py`
  (`plans/pro/<map>/<key>.json`, pooled `plans/pro/_pool/<key>.json`); priors `bounds fit --loo` and
  `checkpoints.reserve_schedule(priors=)`; validation `tools/pro_holdout.py`. Its plumbing run on the three unranked
  traces (`docs/strategy/results/pro_holdout_2026-10-25.md`, `--all-ranks`): the current book has no spot of the right
  tower for 19 of the 34 human placements and a median 61 px distance on the other 15. The `place_sim` paired
  evaluation (simulated vs path-coverage book) was stopped: without pro placements it answers the wrong question.
  Status 2026-11-01 (coordinator; `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §8 and the result files under
  `docs/strategy/results/`): **built from data.** 589 pro spots from the 285 pro-room matches (`book_pro.json`, read
  by `behaviours/pro.json`), the per-map loadout table, 339 pro opening lines (`plans/pro`, floor build: steps
  never urgent, `min_cash` = the recorded cash; evaluated offline, neutral against the earlier builds). Paired Arena
  runs against the best-response rusher: the pro book alone is a gain (`pro_paired_A_book_2026-10-31.md`); pro
  behaviour + map loadout + lines lost 0-40 where champion 0 scored 22-18 on the same draws
  (`pro_paired_2026-10-31.md`): a frozen economy ($299 at round 20), not the build order. Fixes landed since: eco
  above the fix hold / danger pause, the eco floor (the line's quota before every hold), reaction cash; their
  paired run is in progress (`pro_paired_2026-11-01.md`). The open-loop recorded-pro opponent is retired as a
  strength yardstick (72-0-8 with the kill finder off: the bot's round 2-3 eco stream kills openings that leaked
  those rounds on purpose; `pro_scorecard_2026-11-01.md`); the reacting `proline` opponent replaces it (first run
  queued). Next lever if the floor build still loses: the eco income target
  (`docs/decision/ECO_INCOME_TARGET_2026-11-01.md`, the pro income curve's p50 as the floor's licence).
- [ ] **D3 League of exploiters** (**retired 2026-11-01**, review §7.8: null training results, no training before a
  live record exists; code kept) (G4 stage 4; subject changed 2026-10-21: a PSRO loop with a search oracle and a
  distilled champion, over the full decision player). Exploiter oracles searched or trained against the current
  champion (lines, send timing, power use that beat it); the champion re-planned against the meta-solver's mixture of
  past exploiters; an acceptance gate per generation; exploitability tracked per generation (B5) on held-out maps and
  opponents. Preceded by stage 1 (the exploiter class v0: banking / trigger / 10x `br`, searched lines + triggers,
  `exploiters.json` entries with champion id; the baseline exploitability of champion 0 with intervals). Done when:
  the best exploiter's upper bound falls over 5 generations on held-out maps and the champion's Elo against the
  generation-0 pool rises with an interval excluding zero. Depends on: B11, B5, D6, D12.
  Audit 2026-10-21 (`roadmap-audit`): **not started.** What exists: the static exploiter pool
  (`bloonsim/eval/exploiters.json`, `exploiters[:name]` in `tools/evaluate.py`), `br`, the champion registry
  (`decision/champions.py`, champion 0). Stage 1 (exploiter class v0, baseline exploitability of champion 0) has no
  branch yet.
  Status 2026-10-23 (coordinator): **stage 1 done** (`train-exploiters` merged; `docs/training/results/stage1_search.md`
  and `stage1_exploitability.md`, reduced sizes: 4 generations x 8 mutants, 20 games per member, top 2 to 60, 8
  workers). Champion 0's exploitability: worst member `br_10x` 57 % [44, 68] over 60 games on 5 maps; the rest at or
  below 55 %; hydro_dam the weak map (11-1 for `br_10x`, kills at rounds 19-21 by boosted spaced Zebra + MOAB / BFB),
  offside the strong one; no kill in the round-4 / 12-13 windows. The searched genomes did not generalise
  (`xs_g1_8` plays identically to `br_10x`; `xs_g3_8` 55 % on 20). Stage 2 next.
  Status 2026-10-23 (later): **stage-4 code done, no generation run.** `train-genome2`, `train-mixture`,
  `train-league`, `train-distil` merged (`docs/training/G4_STAGES45_PLAN_2026-10-23.md`, `LEAGUE.md`, `MIXTURE.md`,
  `DISTIL.md`); step 0 done (`xs_g1_8` duplicate of `br_10x`, mixture `lg0`). Generation 1 waits for stage 2's `c1`
  (from champion 0 the candidate's counter hooks are off); one generation = a day job (~4 h) + a night job (~11 h)
  at 8 workers.
- [ ] **D4 Learned policy and value over macro actions** (**retired 2026-11-01**, review §7.8: stage-3 policy ranking
  at chance, tau -0.007; no training before a live record exists; code kept) (G4 stage 3; subject changed 2026-10-21: was "orders and
  prunes, never overrides"). A value head (P(win), lives at +60 s) and a policy head over the enumerated
  `MacroAction` candidates, trained by thinks-off self-play (semi-MDP over options, sparse event forks, jitter and seed
  variation) against the stage-1 pool mixture and human data (D5). It proposes and values options on the eco margin
  only: the fork gates survival (vulnerability verdict after the option) and every kill, and a refused option is
  logged. Shadow mode first, then acting. Done when: paired B5 Elo vs the planner line with an interval excluding zero
  on held-out maps, deaths at rounds 19-23 at least halved, no death to a rush the finder judged held. Stop rule: if
  after two training cycles the value's held-out ranking of options does not beat the planner key, keep the planner
  and record why. Depends on: D11, D12, D6; D3's stage-1 pool.
  Audit 2026-10-21 (`roadmap-audit`): **not started.** The hooks it will fill exist but no decision path reads
  `hold_value` / `line_proposal` (`decision/behaviour.py`: "declared", "offline").
  Status 2026-10-23: **code done (`train-macro`, `train-value`, `train-followups` merged), no training run.**
  `docs/training/MACRO.md`, `VALUE.md`; `s3_base.json` (margin arbiter in act mode, priority policy, no weights).
  Measured: a thinks-off self-play game about 47 s to round 9 per core, so the §5.3 loop is sized from the bench
  (about 512 games per generation at 8 workers). Runs pending: bench, loop, rank check, three paired evaluations.
- [ ] **D11 Strategic value and macro-action policy by fast self-play** (**retired 2026-11-01**, review §7.8; code
  kept) (added 2026-10-21; G4 stage 3's
  infrastructure, branches `train-macro`, `train-value`, `train-noise`). The option interface over the action layer
  (initiation, termination, query binding), the semi-MDP environment stepping the pool between option boundaries, the
  thinks-off player with sparse event forks, the self-play trainer (torch for training, numpy-only inference; user
  decision 2026-10-19), the gate in the spend decision, the belief / observation noise hook. Done when: a logged
  self-play match replays to the same decisions on 0 and 16 workers and in two processes, the gate refuses a planted
  unsafe option, and the value ranks eco-now vs save-for-kill on planted economy positions as the fork curve does.
  Depends on: G2 (`act-*`), D6.
  Audit 2026-10-21 (`roadmap-audit`): **not started** (no option interface, semi-MDP environment, thinks-off player,
  trainer or noise hook on main; no `train-macro` / `train-value` / `train-noise` branch). Inputs in place: the
  `MacroAction` candidates and gates (`decision/actions.py`), the logs and the batch forker (G2).
  Status 2026-10-23: **done-when met in tests** (`train-macro`, `train-noise`, `train-value` merged): a self-play run
  gives equal shards on 0 and 2 workers and in a second process; the GATE refuses a planted unsafe option (the B3
  `rhs` board, the option that sells the defence) and the next option is taken; the planted economy set ranks save
  above eco exactly when the exact kill curve kills (6 / 6 with a planted linear policy). The trained value's
  held-out ranking is stage 3's run.
- [~] **D12 Decision log and champion distillation** (**distillation retired 2026-11-01**, review §7.8; the decision
  log, fork log, position dataset and champion registry stay as infrastructure) (added 2026-10-21; G4 stage 0 and 4). The decision log, fork
  log, position dataset, batch forker and champion registry are **done with G2** (`decision/declog.py`,
  `decision/positions.py`, `match/forks.py`, `decision/champions.py`; `docs/decision/DESIGN.md` "Decision and fork
  logs", "Batch forker", "Harness, registry and analysis table"). Open: champion distillation (behaviour cloning of
  the champion's log into a fast policy with an agreement metric, branch `train-distil`) and the stage-2 counter table
  / ordering surrogate on the fork logs (`train-counter`, `train-prior`: `plan_prior` hook with the coverage floor,
  numpy inference, determinism test). Done when: the distilled policy agrees with the champion on >= 95 % of logged
  decisions on held-out games, and the counter table covers >= 95 % of positions sampled from stage-1 games with no
  verdict change. Depends on: G2; D3's stage-1 games.
  Audit 2026-10-21 (`roadmap-audit`): **partial (marked `[~]`): stage 0 done, the done-when not started.** On main:
  `declog.py` (`e0980cf`, `70ff179`), `positions.py` + `match/forks.py` (`ac2e882`..`07e11af`; 534 forks/s on 16
  workers), `champions.py` (`1e92495`), and the `plan_prior` hook with its coverage floor and a numpy float32 score
  function
  (`137ea8b`; `test_alt.npz`). Missing: the distilled policy and its agreement metric, the counter table, the trained
  ordering surrogate (no `train-distil` / `train-counter` / `train-prior` branch).
  Status 2026-10-23: **all three branches merged** (`train-counter`, `train-prior`, `train-distil`;
  `docs/training/DISTIL.md`). The done-when (distilled agreement >= 95 %, table coverage >= 95 %) needs the stage-2
  label run (stopped at ~5 100 of 12 000 positions) and the distil data run (300 shadow games, ~10 h at 8 workers).
- **D1 Hold-table surrogate: retired 2026-10-21.** Its content (a learned ordering of plans and reactions that saves
  forks) is the stage-2 ordering surrogate under D12; a hold table that replaces forks is not built (the decision
  overhead measured in G2 is Python set-up, not fork count: `docs/decision/results/bench_decision.md`).
- **D2 Per-map opening and eco plans by search over the scripted plan's parameters: retired 2026-10-18.** Replaced by
  B10 (the line itself is searched, with the best-response vulnerability as the hard constraint) and the D5 opening
  books.

## Phase E: live play

Status (2026-10-18, merged from `live-e`): the offline half is done; nothing has run against the real client yet.
The pursuit detector (`screen/readers/pursuit.py`, bloons searched along the route polylines) runs on a harder
synthetic bench (round 24, every send type including MOAB-class, grouped and spaced, camo / regrow, 1x and 2x,
path ends; bloons at least 65 % visible count): recall 0.956, precision 0.928, type 0.993, against
0.787 / 0.887 / 0.714 for the old detector on the same bench. Actuation is asynchronous (`actuator.AsyncExecutor`)
and the estimator keeps 10 Hz while 20 actions are executed and verified. Observations are timestamped
(`screen/live.py`) with a `reaction_delay_ticks` hook for the decision layer. The read-only recording plan and tool
are in place (`LIVE_CALIBRATION.md` 6b, `tools/record_frames.py`). Numbers: `docs/io/README.md`. Steps marked
**(user)** are run by the user on the real client; agents prepare them and never send input to an online match.

**Memory feed (user decision 2026-10-19, E8).** The live bot reads the game state from the client's memory and builds
the Observation from it (`bloonsim/live/`, `docs/io/LIVE_MEMORY.md`). Screen perception (E0, E1's perception part,
E3's perception input) is now a **fallback and cross-check** of that feed, never a second decision path; the
actuator (E2) and the latency work (E6) stay. E3's opponent economy reads the memory Observation (cash / income as of
the last net tick) instead of perceived spending.

**Review 2026-11-01: Phase E is the critical path** (`docs/REVIEW_FRESH_2026-11-01.md` §1, §2f, §7.1-7.2). The bot has played zero matches on
the real client; E1, E4 and E5 have waited on the owner since 2026-10-22. The memory feed's path to the ladder is
settled: **the owner decided 2026-11-01 that the bot reads the game's memory in its real online matches**
(decisions log; `docs/ground_truth/RUNBOOK.md` §0 note), so E8 is the primary live feed and `live-armed` can be
merged. Order: **E4 (armed Training run) -> E5 (private match, both sides) -> E10 (first online Arena matches)**. New items that E10 needs and nothing provides (review §6): the in-match lobby steps (`FEATURE_QUEUE` §7: loadout,
map skip, power choice; queuing, rank and stop rules are the owner's, decisions log 2026-11-01), a real-frame
calibration set (E1).

- [x] **E0 Perception to ≥ 0.9 on the synthetic bench** (merged from `live-e`). Bloons: recall 0.956, precision
  0.928, type 0.993 on the harder bench (`tests/screen/test_screen_bench.py` requires ≥ 0.92 / 0.9 / 0.95, 2x
  recall ≥ 0.9, detection CPU < 150 ms). Weak spots: White on the white path (0.65 recall), bloons under 30 %
  visible (0.54). Whether detection keeps 10 Hz on dense frames (70-120 ms CPU per side) was measured only on a
  loaded machine; the early-game loop holds 10 Hz.
- [ ] **E1 Live calibration on the real client (user).** The plan is in `docs/io/LIVE_CALIBRATION.md` (steps 1-6b,
  read-only; recorder `tools/record_frames.py`: per map 5 stills, 4 clips, one 30 Hz timing run, about 500 frames,
  park / the_rift / hydro_dam first; then `live --latency-log` for the real reaction delay); the provisional HUD
  layout (`screen/layout.py` `live_guess`) is replaced; the round timer is read; which opponent fields the client
  really shows is checked (B4a, `FEATURE_QUEUE.md` §2). Done when: perception accuracy is measured on recorded real
  frames and the layout is no longer provisional. Depends on: the user's recordings. Still missing on our side: a
  labelling and overlay tool for scoring real frames.
  Status 2026-11-01: blocked on the owner since 2026-10-22 (review §7.1); next session date open (owner question 6).
  Status 2026-11-02 (`live-layout`): the practice match's tablet HUD is measured from the autonomous route's
  screenshots (`screen/layout.py` `tablet_layout`, not provisional; LIVE_CALIBRATION §4): shop, tower panel (Sell,
  Set Target = `aim`), upgrades, tier pips, powers, Quit, Income Boost; cash / income / lives / round / timer /
  sell / targeting read right on 3 real frames; `screen_calibration/calib_tablet.json` (mondrian, our field
  mirrored for the taped opponent field, backing scale 2). Pending: the arena send panel and toggles, power faces.
- [x] **E2 Asynchronous actuation with measured latency** (merged from `live-e`, synthetic real-time loop).
  `actuator.AsyncExecutor` runs on its own thread and is verified by later frames; the loop spends at most 0.15 ms
  per frame in actuator calls and holds 9.99 Hz during 20 actions. Click-to-screen 43 ms mean (p95 109),
  click-to-verified 171 ms mean (p95 234). Real numbers come with E1 (`live --latency-log`). Open: the planner's
  cash checks allow one income payout of slack, so a refused send can pass verification.
  Status 2026-10-22 (G3, `live-inputs` / `live-powerready`): the open item is closed. On the memory feed no check
  reads cash: every action is verified by the importer's event in the next frames (`live/actuate.py`, LIVE_CALIBRATION
  §7b), a send's camo / regrow flags included; a power the engine would refuse (no use left, cooling down) is refused
  before any click and handed back to the policy as the engine's reject. Dry runs on the recorded traces: 0 plan
  errors (mine 156 / 158 + 2 rejected by design, swamp 219 / 219).
  Status 2026-11-01 (`live-aim-act`): the armed backend is the in-process ring (`btv/inproc.py` `InProcBackend`
  behind `live/run.py` `WindowInput`: screen points minus the window origin; refused unless the `/btdb_input`
  segment is live); `QuartzBackend` is no longer constructed anywhere in `bloonsim/live/` (owner rule 2026-10-26).
  SetAimPoint is planned and verified: a Dartling's aim is one pointer move to the shared hover point (no click), a
  Mortar's is select + target button (layout key `aim`, a placeholder in `live_guess` until the owner's screenshot)
  + one click on the point; verified by the tower record's `manual_x/y` (CBaseTower+0x264) within 8 units. The
  loop appends `AimPolicy` on decisions that issued nothing while the actuator is idle (so aims never queue ahead
  of the player's actions and cannot burst); aims do not count towards the rate / action caps. Dry run on the Dartling trace (interchange, Battles TV slot 0): 0 plan errors.
  Unconfirmed until the first Training launch: the window offset and scale, the gesture on the real client, the
  move-to-aim latency.
- [~] **E6 End-to-end observation latency** (synthetic half merged from `live-e`). `screen/live.py` timestamps
  capture, wait, perceive and build; synthetic end-to-end latency 108-144 ms mean (p90 135-192 ms), a reaction
  delay of 9-12 ticks; `FreshnessLog.reaction_delay_ticks()` / `slot_kwargs()` feed `PlayerSlot`. Done when: the
  real distributions are measured in E1 and fed into the B4b view latency and the B11 modelled latency.
  Status 2026-10-22 (G3 W1, `docs/live/results/g3_w1w2_2026-10-22.md`): on the memory feed replayed in real time
  (ring channel, 8 workers, no game running) a frame is 7-9 ms old p50 / 15-16 ms p95 when read and an act takes
  0.5 ms p50 / 6-7 ms p95; the think results are the slow part: periodic thinks land 42-122 ticks (p95) after the
  modelled `latency_ticks` 30, rush thinks 18-49 after `rush_latency_ticks` 12. The real click-to-verified numbers
  come from the armed Training run (E4); the modelled latencies move to the measured ones after C10 (plan doc "G3
  status").
- [~] **E3 Opponent economy live.** The B4b belief fed by perception: send inference from the bloons on our track
  and the opponent's visible spending (replaces `screen/estimator.py` `OpponentEconomy`, whose `eco()` and `refund()`
  are never called today, so its bounds only widen). Done when: on a recorded real match the cash interval contains
  the true value (from the trace) at every income tick. Depends on: E1, A3, B4b.
  Status (branch `live-sends`, synthetic half): `screen/sends.py` fills `Observation.own_field_sends` in the engine
  layout from the tracked bloons (natural schedule anchored on the HUD round, set spacing, motion checks, blimp
  pieces); emitted waves call `OpponentEconomy.spend` / `eco`. Synthetic validation against the engine's field
  (`screen/sendbench.py`): see docs/io/README.md "Send inference" for the numbers. Open: the real-client clips of
  `LIVE_CALIBRATION.md` 6c; `refund()` still never called; the B4b belief is not yet fed from the screen.
- [ ] **E7 Decision player live, dry run.** B11 on perceived state at 10 Hz with E6's latency; decisions logged, no
  input. Done when: on recorded real frames the kill and vulnerability verdicts match the sim's on the same position
  (from the trace), and the time from frame to decision is inside the tick. Depends on: B11, E0, E3, E6.
  Status (branch `live-loop`): the real-time loop on the memory feed (`bloonsim/live/loop.py`, LIVE_MEMORY.md §10):
  decider thread with wall-clock deadlines (partial verdicts), rush pre-emption, dry-run actuator, latency log;
  measured on the 7 recorded traces in real time with 2 fork workers: frame age 4-5 ms p50, send -> event decision
  p95 426 / 425 ms (mine / park), 1203 ms (swamp, late-game forks); most thinks are cut by the deadline at 2 workers.
  Status 2026-10-22 (G3, `live-async` / `live-resident` / `live-warm`; results doc above): deferred thinks on a
  think thread, the act never forks (0 deadline hits); one decision per 6-tick frame on all four recorded feeds;
  threat think wall 0.66-0.77 s mean (max 1.3-2.1 s), kill 0.10 s (swamp 1.13 s). Verdict-vs-sim equality on a
  recorded position is the W1 determinism step (0 differences, lockstep). Open: the think latency against the model
  (E6 status) and the refused native specs (Heli 1-1-1-1, some upgrades: 20 lost thinks of 9252 decisions;
  `sim-native-gaps`).
- [ ] **E4 First inputs offline (user).** Tutorial / solo, never online first (`LIVE_CALIBRATION.md` step 7). Done
  when: the bot completes an offline match with every action verified by perception. Depends on: E2, E7.
  Status 2026-10-22: tools ready (`python3 -I tools/venv_run.py . -m bloonsim.live.run live --calib
  screen_calibration/calib.json --armed --workers 8 ...`, G3 plan §5.3; verification is by memory, not perception).
  User decision 2026-10-22: this run is also the E8 / E1 / E6 validation (no separate sessions). Blocked on the
  calibration: no `screen_calibration/` exists; the user's screenshots of a Training match (shot1 mandatory) come
  first, an agent builds the layout from them.
  Status 2026-11-01: blocked on the owner since 2026-10-22 (review §7.1); first step of the critical path E4 -> E5
  -> E10; next session date open (owner question 6).
  Status 2026-11-02 (`live-practice`): no hand needed any more. `python -m bloonsim.live.run practice --calib CALIB
  --armed [--loadout DartMonkey,MortarTower,DartlingGun] [--max-ticks N] ...` launches the game with the dylib,
  walks into a Battle School practice match (`bloonsim/live/practice.py`, the route of `tools/take_lobby_shots.py`,
  17 real runs; the tool now uses the same class), runs `live --armed` on it, leaves and quits
  (`LIVE_CALIBRATION.md` §7b). The guard accepts all five practice traces of 2026-11-02 (offline Training). Open:
  a calibration for the practice map (the lobby's map varies: `--calib` takes `{map}`), the first real run.
  Status 2026-11-02 (branch `live-overlay`, owner ask): the live overlay to watch this run, `python -m
  bloonsim.live.overlay --session DIR` (FEATURE_QUEUE §1): read-only (input ring, screen segment, memory ring, the
  runner's logs), a click-through window over the game: cursor + labelled clicks, state / decision / rush strip,
  disarm / stop / window-lost banners. Dry-tested on replays and on a replayed ring, not yet next to the game.
- [ ] **E5 Private match vs own second account (user).** Done when: a full private match is played and recorded (A1
  tooling) and the trace is diffed against the bot's own predictions. Depends on: E3, E4, B4a. This is the step
  before any online play.
  Status 2026-10-22: the diff tool is `bloonsim.live.predict` (`--guest <B trace>` for an exact belief check through
  the match layer's client mode); the self-check on a spectated trace is informational only (1 clean row of 74: the
  real players' actions disturb every fork window). Waits on E4 and the user's §7 answers (E5 mode, account B's
  recorder, the recorder in matchmaking).
  Status 2026-11-01: blocked on the owner (review §7.1); second step of the critical path; the recorder's arming is
  settled (decisions log 2026-11-01), the account is owner question 2.
- [~] **E8 Memory feed** (branch `live-memory`, offline half done; `docs/io/LIVE_MEMORY.md`). One importer
  (`bloonsim/live/importer.py`: recorder snapshot -> engine `MatchState`, with synthesised SEND_STARTED and other
  events, tick renumbering, upgrade order) and the engine's own `build_observation` on it under
  `VisibilityConfig.memory()`; the finders fork from the same state (`Importer.fork`). Equality gate against the
  spectator replay of every recorded trace: zero builder mismatches (7 traces: 3 Battles TV, 2 Sandbox, 2 Training;
  40438 observations, both players, every 6th tick); fork projection digest equal
  to the replay's at every sampled tick (explained differences masked: the replay's own divergence); the fork loses
  projectiles, non-Camo/Regen statuses and engine-internal bloon data. Feed: `MemoryFeed` over the growing recorder
  file, `ReplayFeed` in real time; per-tick delivery 15.6 ms p50 / 22 ms p90 end to end (age 0-2 ticks), the
  recorder's file channel adds 0.5-1.5 s. Done when: (user) the read-only validation session of LIVE_MEMORY.md §7
  passes on a Training match, and the recorder gaps that block live play are closed by the user's decision: the
  recorder staying armed in matchmaking (dormant today), a low-latency channel (shared-memory ring), the net-tick
  and round-ended hooks. Depends on: the user's session; B4b for `latency_s` (measured mirror lag).
  Status 2026-10-22 (G3): the agent side is done: shared-memory ring `/btdb_live` (64 x 1 MiB, reader + writer,
  `feed watch --channel ring`), frame v6 with `round_end`, `wall_ns` and the net-tick record from a real vtable hook
  (377/377 static checks), importer exact on v6, opponent cash = the raw `NET_SYNCED` value (316/316 ticks equal to
  the harness). Still dormant in matchmaking (user decision §7 Q1 of the G3 plan). The ring has never run against the
  live game: the armed Training run (E4) is its validation (user decision 2026-10-22, no separate session).
  Status 2026-11-01: **the primary live feed** (owner decision 2026-11-01: the bot reads memory in real online
  matches; decisions log). `live-armed` (the recorder armed in matchmaking behind its two locks) is no longer held
  on a decision; it waits only for E4. The harness default `visibility = "memory"` is right.
  Status 2026-11-01 (branch `live-armed`): built and unit-tested: `build.py --matchmaking-mode` (mode file
  `matchmaking`) + `launch_traced.py --allow-matchmaking` + the typed line keep the bot's own live online match armed,
  ring only, in-process input allowed (RUNBOOK §0); both builds compile, 753/753 static checks. Unconfirmed until the
  first real launch: the game accepting in-process input online, and no disconnect from staying hooked.
  Status 2026-11-01 (`live-aim-act`): `live.run live --armed --online` exists on the Python side: `OfflineGuard`
  `allow_online` accepts a live online Arena match only when `tools/trace/build/btdb_recorder.mode` says
  `matchmaking` and the typed line `I accept the ban risk` was given. The mode file and the matchmaking build come from
  `live-armed` (merged the same night); the main checkout's dylib is built in mode `default`, so every online
  match is refused until the matchmaking build is made on purpose before an online session.
- [~] **E9 Battles TV auto-recorder** (added 2026-10-25; design `docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`;
  feeds D5 / D10). Unattended: launch the game with the recorder, read the top-100 leaderboard, open those players'
  Battles TV matches (never chosen by medals), record each to the end, quit, run `tools/build_dataset.py --check`.
  Done when: an unattended session (S4) writes finished default-rules traces of top-100 players with rank sidecars
  that `build_dataset.py --check` counts as ranked. Status 2026-10-25: **built, never launched.** `bloonsim/btv`
  (branches `btv-process`, `btv-screenstate`, `btv-navigator`, `btv-picker`, `btv-session`, `btv-memscreen`,
  `btv-seams`), 209 tests with fakes; recorder v6 plus the `players` record and the `/btdb_screen` segment
  (`tools/trace/gen_layout.py` 450/450 static checks). The gated commands D0-D3 and S4 (design §5, gates §7) wait for
  the user's go.
  Status 2026-10-31: **superseded by the headless replay harvest** (`-m bloonsim.btv harvest`, `docs/live/
  BTV_HEADLESS_2026-10-29.md`): the dylib calls the client's own Battles TV list / download functions from the main
  menu, no clicks, no screen; the replay FILES are the dataset (`docs/live/REPLAY_DUMP_2026-10-29.md` §7). The gate is
  the arena room (bosses / ZOMG / BFB / tournaments, user's arena order 2026-10-29), not the leaderboard rank. The
  overnight watch of 2026-10-30 saved 273 replays (section 8f); 285 pro matches are in the dataset. The screen-driven
  recorder (`script` mode) is **not maintained any more** (review 2026-11-01 §5: superseded four days after it was
  built; the harvest is the only route).
- [ ] **E10 First online Arena matches (owner go)** (added 2026-11-01, review §7.1). Done when: the bot has played
  10 recorded Arena matches (any account: owner 2026-11-01), at the arena the owner picks, with every loss replayed
  in the sim and classified (perception / actuation / verdict / strategy), and
  the plan rewritten from those losses. Depends on: E4, E5, the lobby and session automation (`FEATURE_QUEUE` §7),
  the in-match lobby steps of `FEATURE_QUEUE` §7 (queuing and rank are the owner's). Nothing is sent to an online match
  without the owner's explicit go. The reading of each match: `tools/match_reading.py --session <dir>` (branch
  `match-reading`, 2026-11-02; `docs/io/LIVE_CALIBRATION.md` §8): rounds, actions, the decisions at each rush and leak,
  the sim replay and the class of the fatal moment with the first fix (on E4 armed run 2: strategy, the line's
  opening names towers the practice loadout lacks, nothing bought in 44 decisions; on `e10_match1`, patch Arena,
  lost in round 3: actuation, all 4 BombTower placements failed verify and the trace shows none landed, 19 sends
  refused by the pending `send_panel`).
  Status 2026-11-02 (`e10-first-match`): **match 1 of 10 played** (owner's go for one match): `python -m
  bloonsim.live.run arena` (locks: `--armed --online`, once file, mode file, typed line) walked to Yellow Stadium by
  itself, matchmaking in 58 s, the guard accepted the live online Arena match and the bot's input reached the game
  online; lost in round 3 with no tower (`game_data/live_sessions/e10_match1/reading.md`). Causes: the lobby picks
  landed during its intro (random loadout Bomb / Spike / Ace) and the modal rules popup (CRuleSetPopup) was never
  closed (prime suspect for the four lost placements). Fixed on the branch: picks after the picker shows, every
  `*Popup` closed before the bot plays, the rematch screen's BACK. Next: the arena send panel into the tablet layout
  (measurements in the reading §0d), then match 2 on the owner's go.

## Why this order

The engine had to be exact and fast first (Phase C), because every verdict the bot acts on is a fork on it; that is
done, and C4 / C9 only widen the fork budget. Phase B comes next because it is the bot: the kill finder and the
vulnerability finder answer the two questions that end matches, and they need the rush enumeration, the shared
reaction policy and an honest belief before their verdicts mean anything; the planner sits on top because its hard
constraint is the vulnerability finder; evaluation against best response runs alongside so no step is judged against
scripted mirrors. Phase A runs in parallel because it needs the user's recordings, and its economy items gate the
final numbers of the planner, not the code. Phase D waits for a decision player worth training against (B11), an
evaluation that measures exploitability (B5) and a player side fast enough to generate games (D6); the replay
dataset starts now because it needs only traces. Live play (Phase E) proceeds in parallel on perception and
latency, the real bottleneck for reacting in time, and reaches the real client only through the user's calibration,
offline inputs and the private match.

**Re-ordered 2026-11-01** (`docs/REVIEW_FRESH_2026-11-01.md` §7): the order above produced an exact engine, a decision layer and a pro-data
pipeline, and no match on the real client. From 2026-11-01 Phase E is the critical path (E4 -> E5 -> E10); Phase B
work is limited to what the D9 pro-position score and the `proline` scorecard can measure in minutes (the
profile tracker, B8's human reaction delays, the finders' calibration), one 40-game paired run a week at most;
Phase D is retired until a live record exists; Phase A's open economy items (A7, rules, boss rounds) are read
against the ladder's actual mode once it is written down.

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
| 2026-10-18 | Goal restated: better than any human at BTD Battles 1. No scripted play: the bot constantly checks, from the enemy board and resources, whether any rush (with powers) knocks them out, and checks its own vulnerabilities, as an always-on instant-win condition next to optimal play. The real-time part is a live-play problem (perception and actuation latency), not a search-speed problem. | user |
| 2026-10-18 | Scripted strategies are demoted to a prior (the planner's initial line) and a smoke-test opponent. Strength is measured against best-response and exploiter opponents and real human play; scripted mirrors are not evidence. Phases B and D rewritten accordingly (B6, D2 retired). | user, in discussion |
| 2026-10-18 | Red Hot Spikes piles hit camo bloons (binary `CWeapon::Fire`): the one approved engine-rule change; goldens regenerated, `semantics-v1` moved (merge `a21011e`); recording R1 to confirm. | user, after the Python reference audit |
| 2026-10-25 | Redirect: no more training on the hand-built strategy. The defaults (strategy lines, loadouts, placements) are pulled from the Battles TV matches of top-100 leaderboard players; medals are never used; the loadout is per map and data-driven. No game launch or recording without the user's explicit go. | user; `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`, `docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md` |
| 2026-10-28 | Goal restated: farm medallions in the Battle Arena ladder and reach rank 1. Not Assault-only; Arena matches at ZOMG and above are the study material. Recordings need only placements, ability uses and bloon sends (the sim is verified; behaviour is what is analysed). Data from all pro play, not from chosen players. | user |
| 2026-10-29 | Pro = the arena room: bosses, ZOMG Superdome, BFB Colosseum, tournaments (MOAB Pit and Ceramic Crucible are below pro level; Card Battle / Defense never). The dataset is the replay files the client downloads, harvested headlessly by the dylib calling the client's own Battles TV functions (no clicks, no screen); no parallel recordings; the leaderboard rank is not the gate. | user; `docs/live/BTV_HEADLESS_2026-10-29.md`, `docs/live/REPLAY_DUMP_2026-10-29.md`, `PRO_DATA_TO_DEFAULTS` §8 |
| 2026-11-01 | **The bot reads the game's memory during real online matches.** The injected dylib stays armed (read-only memory feed, in-process input ring) in the bot's own Arena matches; this restates the 2026-10-19 memory-read decision, which the runbook's "dormant in matchmaking" rule had contradicted. The recorder still never writes game memory, and the rule stays for every session where the bot is not the player. The ban risk is the owner's accepted risk. | user ("obviously it can read memory during a real match"); review 2026-11-01 Q1; `docs/ground_truth/RUNBOOK.md` §0 note |
| 2026-11-01 | **All top arenas, normal rules.** The bot must be able to play every top arena (ZOMG Superdome, BFB Colosseum, boss arenas, tournaments); the plan assumes the normal Arena ruleset and models no special arena rules (boss rounds and other modifiers are out of scope). Coordinator reading, to confirm: the pro tables (openings, profiles, loadouts) are built from normal-rules games, so matches with special rules (boss rounds) are excluded from the economic statistics; powers follow the normal rules. | user ("it should be able to play all top arenas but assume no special rules just normal"); review 2026-11-01 Q3-Q4 |
| 2026-11-01 | **The bot's job is to win the match; the owner handles the account, rank and queuing.** The account does not matter (no account-risk policy needed); the ladder model, matchmaking, medallion budget and session stop rules are the owner's, not the bot's: the bot must win the game it is in. | user ("account doesnt matter just have a bot that wins the game i will worry about rank / queuing etc."); review Q2, Q5 |
| 2026-11-01 | **Copying pros is allowed.** Imitating pro decisions from the replays (openings, per-round profiles, behaviour cloning as a policy prior, pro-cloned opponents) is in scope whenever it wins; the 2026-10-25 rule forbade training on the hand-built strategy, not learning from pros. "The point is to win; if that's optimal it's optimal." | user; review Q7, §2c |

**Pending owner decisions (review 2026-11-01, `docs/REVIEW_FRESH_2026-11-01.md` §8).** Not settled; each one changes the plan above.

| # | Question | Plan items it decides |
|---|---|---|
| 1 | ~~May the recorder dylib stay armed in a matchmaking Arena match?~~ **Answered 2026-11-01: yes** (decisions log). E8 stays the primary live feed; E0 / E1 / E3 stay the fallback; the harness `visibility = "memory"` default stands. | settled |
| 2 | ~~Which account plays online, and can it be lost?~~ **Answered 2026-11-01: the account does not matter.** | settled |
| 3 | ~~Which ruleset and power choice does the ladder use at ZOMG+?~~ **Answered 2026-11-01: all top arenas, normal rules, no special rules modelled** (decisions log). Open detail: which powers the bot itself picks under normal rules (today the three boosts). | settled; harness mode and dataset filter = normal rules |
| 4 | Exclude boss-arena matches (unmodelled boss rounds) from the economy data and openings? **Coordinator reading of the 2026-11-01 rules decision: yes, special-rules matches leave the economic tables; one word from the owner confirms or reverses.** | `PRO_DATA_TO_DEFAULTS` §3 / §3b filters |
| 5 | ~~What is "rank 1" numerically?~~ **Answered 2026-11-01: the owner handles rank and queuing; the bot's job is to win the match.** The ladder model (`docs/strategy/LADDER_2026-11.md`) and the queue / stop-rule parts of `FEATURE_QUEUE` §7 are the owner's, not plan items. | settled |
| 6 | When are the E4 (Training) and E5 (private) sessions? | E4, E5, E10 dates |
| 7 | ~~Does the rule permit behaviour cloning of pro decisions from the replays?~~ **Answered 2026-11-01: yes, copying pros is allowed; whatever wins is optimal** (decisions log). A pro-cloned prior / opponent is a plan option (`PRO_DATA_TO_DEFAULTS` §3b). | settled |
| 8 | Retire `br` as the champion gate (pro-position score + `proline` instead) and move the roadmap history to an archive? | `AGENT_RULES` §4, DESIGN "Design of record", H9 |
