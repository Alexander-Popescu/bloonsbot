# Pro yardstick: the decision layer against recorded pro matches (D9 on real data, 2026-10-30)

Branch `pro-yardstick`. ROADMAP D9 "Human positions as a test set", moved from the four traced matches of
`bloonsim/trace/humanpos.py` to the real-match dataset (`game_data/datasets/real_matches`): every pro-room record
(bosses, ZOMG, BFB, tournaments; `dataset_tables.room_is_pro`), all of them Battles TV replay files today. The bot's
verdicts at a position are compared with what the top player did there and with what happened next. Human data is a
test set here, never training data.

Code: `bloonsim/trace/propos.py` (positions, reconstruction, fidelity, scores, metrics), `tools/pro_positions.py`
(the `build` / `score` commands, the report), `tests/decision/test_pro_positions.py` (synthetic data only; the
committed fixture `tests/decision/fixtures/pro_positions_synthetic.jsonl` holds three made-up positions).

## 1. What a position is

A position is a recorded match at an engine tick `S`: the state after every tick before `S` (an input stamped at `S`
is the decision taken there, `decision.positions.replay_to_tick`'s rule). Four kinds:

| kind | where `S` is | the human action | the recorded outcome |
|---|---|---|---|
| `rush` | the first send of every D5 rush (`dataset_tables.rush_events`, either side) | the rush: its sends, cost, Bloon Boost, powers the plan cannot play | the D5 window (lives before / lost, death, the defender's reaction and its delay) |
| `leak` | 300 ticks before the first lost life of every leak episode outside a rush window (`humanpos.find_events`) | the attacker's sends up to the last drop (none: a natural-round leak) | the episode |
| `place` | a human PlaceTower of either player | tower type, spot | the next 30 s |
| `upgrade` | a human UpgradeTower of either player | tower, path, tier, upgrade name | the next 30 s |

`place` / `upgrade` are sampled: at most `--per-match` (default 8) per match and kind, spread evenly over the match
(index `round(i (n - 1) / (k - 1))`, blind to fidelity). Every position also stores both players' state summary in
the simulator (cash, income, lives, round, towers with tiers and spots), the record's latest sample before `S`, the
outcome over the next 30 s for both players (lives lost, death, the decisions each player made), the lottery towers,
and the replay's own outcome (below). Files (git-ignored data): `game_data/datasets/real_matches/positions/<tag>.jsonl`
(a header line + one line per position), `<tag>_build.json` (per match: the replay, the first core rejection, the
first sample outside the tolerances), `<tag>_score_<behaviour>.{json,md}`.

## 2. How the states are rebuilt, and how faithful they are

**Replay-file records** (`battles_tv_replay`, all 12 pro records): the stored timed inputs of BOTH players are played
forward from tick 0 in the Python engine (`trace.diff._new_match`: placement-ordinal tower references resolved as the
placements are accepted), seed 0 (a replay file carries no seed), as a participant match (no spectator), with
`UnknownsConfig.assist_auto_collect` on: the replay file has no banana-collection clicks, only per-round counts, and
auto-collect is what brings the cash ledger back within one banana of the record (DUXLVOX: a -$60 drift and a
refused Apprentice placement without it, +-$60 with it and the sim's end 17 ticks from the recorded death). The
state is cloned at every position tick; the fork base is that state with the participant configuration and
auto-collect off (`propos.fork_base`). **Trace records** (`--all-rooms` only) replay their stored mirror inputs in
spectator mode; the trace file itself is not read, so their check is the sample check below, which their
`SetLives` / `SetCash` mirror inputs make weak.

**Fidelity check** (`propos.fidelity`): the record's own GT samples (cash, income, lives every ~2 s per player)
against the simulator. A position is `low_fidelity` when (a) the simulated match ended before `S`, (b) a PlaceTower /
UpgradeTower / SellTower of either player was refused before `S`, or (c) one of the last 3 samples before `S` is off
by more than max(3, 5 % of the lives) lives or max($150, 10 %) cash, each sample compared with the best simulator
tick within 15 ticks of it (the GT clock and the input stamps differ by a few ticks; without the window a payout on
the other side of a sample counts as a whole income of error: with exact ticks 80 of 425 positions passed, with the
window 93, with the 5 % lives share 130). Other refused inputs before `S` (sends, powers) are counted
(`fidelity.rejected_other`) but only their effect on the samples flags a position. Low-fidelity positions stay in the
file with their reasons and are left out of the scores.

**Fidelity measured on the 12 pro matches** (425 positions):

| rounds | 0-4 | 5-9 | 10-14 | 15-19 | 20-24 | 25-29 | 30+ | all |
|---|---|---|---|---|---|---|---|---|
| high fidelity / positions | 62/72 | 27/63 | 23/70 | 12/89 | 6/73 | 0/15 | 0/43 | 130/425 (31 %) |

* By kind: rush 51/179, leak 15/55, place 34/95, upgrade 30/96 high fidelity; every high-fidelity state is natively
  forkable (`fast.bridge.check_supported`).
* Every one of the 12 simulated matches ends early by lives (e.g. DUAATBU 8 728 of 52 549 ticks, DUAGFDM 5 120 of
  25 324, DUXLVOX 14 255 of 15 011); the simulated winner is the recorded one in 7 of 12.
* The first sample outside the tolerances comes at tick 1 315-26 774, median ~3 960 (about round 4). Reasons over
  the 295 low-fidelity positions (several per position): a core input refused before `S` 202 (always an
  UpgradeTower `insufficient_cash` first: the downstream of a cash or a lives drift), the simulated match already over
  188, lives off 145, cash off 89.
* Refused inputs over whole matches: `SendBloons queue_full` in 9 of 12 (the engine's send queue is full where the
  game took the send; DUAXCUA's first divergence: a Blue send refused at tick 1640, $25 short at the 1798 upgrade,
  then $874 off), `send_locked` (DUSDDCV 15, DUAXCUA 7, DUBEEVR 5), `TowerCommand no_such_tower` by the hundred in
  DUAFLPX / DUSDDCV / DUSFVMK and `SetTargeting no_such_tower` 38 in DUSFVMK (the replay's tower references and
  command names, `bloonsim/replay/record.py`), `ActivatePower power_invalid_target` (DUSDDCV).
* Inside the high-fidelity set, the replay of the recorded inputs over a rush / leak window agrees with the record on
  leak vs no leak in 56 of 66 positions (exact lives lost in 44, mean error 5.9 lives); over the 30 s after a
  decision in 121 of 128 player-windows. This is the replay with the humans' own play: where it disagrees, the
  finders cannot be expected to agree (the report names it as the cause "engine").

## 3. The metrics

Per position, through the decision layer's public entry points on the fork base (`propos.score_position`):

* **rush, kill finder** (`killfinder.find_kill`, the recorded plan `humanpos.recorded_plan` from the attacker's side,
  attacker cash max(its cash, the plan's cost + 1) so the whole recorded rush is playable, default reactions, at most
  6 forks of 30 s): predicted lethal (a robust kill) vs the recorded death; the no-reaction fork's lives taken vs the
  recorded lives lost up to the fork's own end. A replay record has no receiver queue, so the waves' spawn ticks are
  estimated (`propos.fill_waves`: the sender's waves leave one after another, `quantity` bloons `interval` s apart);
  without it the finder's horizon ended before the rush had spawned.
* **rush and leak, vulnerability finder** (`vulnfinder.find_vulnerabilities` from the defender's side, the recorded
  sends as the plan, none for a natural leak (the no-rush baseline), `ReactionPolicy` defaults, tolerance 0, at most 8
  forks of 30 s): "breaks" (broken / dead) with the bot's reactions and without them (the plan's no-reaction fork) vs
  "the defender lost a life". Leak positions are all positives (recall only).
* **place / upgrade, SearchPlayer** (the `--behaviour` asked for, champion 0 = `default`; the `selfplay` compute
  preset: small budgets, in-process forks) in the actor's seat for 15 s from `S`, opponent idle: its first
  PlaceTower / UpgradeTower (kind, tower type, spot distance to the human's spot when both placed the same type,
  timing delta, upgrade path), and the rank of the human's tower type in its candidate rows (the arbiter's
  `DecisionRecord.candidates`).

The report (`<tag>_score_<behaviour>.md/json`): precision / recall / accuracy per question, lives errors, per map,
per arena room, the 25 worst disagreements with the clearest cause the record shows (`tools/pro_positions.py
cause_of`: "engine" when the replay of the recorded inputs already disagrees with the record, "horizon" when the
kill fork ended before the recorded death, the defender's recorded reactions, attacker sends after the rush inside
the window, an attacker power the plan cannot play, a fork-refused send, the lottery tower, "the bot's line
restarts at step 0"). Compute bound: `--max-positions` (default 200) high-fidelity positions shared over the kinds.

## 4. First numbers (behaviour `default` = champion 0, code `cdbdea9` + this branch)

Pro rooms, 12 matches, 130 high-fidelity positions scored (all of them), **28.5 s wall on 4 workers** (build 75 s:
the 12 replays). Kill forks per position mean 2.1 (max 6, 14 ms), vulnerability forks mean 2.7 (max 8, 10 ms), a
decision position 0.3 s mean (max 4.3 s).

| question | n | tp | fp | fn | tn | precision | recall | accuracy |
|---|---|---|---|---|---|---|---|---|
| kill: robust kill vs recorded death | 51 | 0 | 1 | 0 | 50 | 0 | - | 0.98 |
| kill: no-reaction fork leaks vs recorded leak | 51 | 8 | 5 | 1 | 37 | 0.62 | 0.89 | 0.88 |
| vuln: breaks with the bot's reactions vs leaked | 66 | 10 | 4 | 14 | 38 | 0.71 | 0.42 | 0.73 |
| vuln: breaks without reactions vs leaked | 66 | 16 | 5 | 8 | 37 | 0.76 | 0.67 | 0.80 |
| vuln, leak positions only (with reactions) | 15 | 7 | 0 | 8 | 0 | 1 | 0.47 | 0.47 |

Kill: lives taken by the no-reaction fork minus the recorded loss up to the fork's end: mean absolute error 16.3,
bias +13.5 (the frozen defender loses more than the human, who reacted). No high-fidelity rush ended in a recorded
death (the deaths are late, where fidelity is gone), so lethal recall is not measurable yet.

| decisions | n | bot built within 15 s | same kind | same tower type | spot px median (same type) | timing delta median | human tower in candidates |
|---|---|---|---|---|---|---|---|
| place | 34 | 18 | 17/18 | 3/18 | 29.5 | 0.1 s | 2/34 |
| upgrade | 30 | 16 | 0/16 | 9/16 (placed that type) | - | 2.9 s | 0/30 |

Per room (kill lethal accuracy / vuln accuracy / place same type): Current_Tournament 0.98 (46) / 0.78 (51) / 0.17
(22); ZOMG 1 (3) / 0.67 (9) / 0 (5); BFB 1 (2) / 0.5 (4) / 0.33 (3); Boss_Dreadbloon and ZOMG_Club have no
high-fidelity rush. Per map in the JSON report (battle_park 34 rushes, yellow_brick 12; the others 0-2).

**Second line, Ceramic rooms** (`--rooms ceramic`, below pro level, 10 matches): 315 positions, 52 high fidelity
(rush 13, leak 10, place 16, upgrade 13); 9.3 s. Kill: no recorded death, no false kill (8 judged, 5 unjudged:
4 unresolved forks, 1 "already" dead without the rush); leak question precision 0.67, recall 1.0, lives MAE 62.
Vuln with reactions precision 0.88 / recall 0.78, without 0.83 / 0.83. Place: 12 acted, 12 placements, 2 of the
human's type, spot median 45 px; upgrades: 10 acted, none an upgrade.

## 5. The biggest disagreements

1. **DUACHLE:rush00 (round 5, false kill).** 2 Pink + Blue + 36 Green: the kill finder calls it a robust kill (150
   lives); the human lost 3. Causes: the defender's recorded reaction (4 builds) is stronger than the finder's
   reaction sets; the fork refused the Green sends as `send_locked` partway (a round / unlock difference); the replay
   of the recorded inputs loses 0 (the record 3).
2. **DUACHLE:rush25 (round 22), DUSCEPR:rush00 (round 3), DUACMYR:rush02 (round 7): "held" with the bot's reactions,
   the human leaked 98 / 31 / 21.** The bot's reaction catalogue (Boost, the policy's buys) holds forks the humans
   did not hold; DUACHLE's rush also continued: 50 more attacker sends inside the window (the recorded plan stops at
   the D5 cluster). This is the main vulnerability error: recall 0.42 with reactions vs 0.67 without.
3. **DUBEEVR:leak00 / leak01 (round 1, Speed + Play With Fire): recorded 17 and 29 lives lost, the replay of the
   recorded inputs loses 0.** Engine / ruleset: Play With Fire sends to self (the record's sends are unattributed);
   EcoNerf is a power the plan cannot play.
4. **DUACGGB:rush03 (5 Lead, round 13), DUAXCUA:rush00 (20 Red, round 2): the finder breaks, the human held; the
   replay itself loses 42 / 81.** Engine differences inside the window after a faithful start (a MonkeySub lottery
   board in DUACGGB).
5. **Natural leaks** (DUACGGB:leak00 7 lives, DUXLVOX:leak00 5, DUSCEPR:leak01 4): the 30 s no-rush baseline loses
   nothing; the cause is not clear from the record (small, early leaks; the replay agrees with the record on some).
6. **Decisions.** The SearchPlayer's first candidate is `line:0:place:Bloonchipper` at almost every position: its
   stored line restarts at step 0 when it is dropped into a match (line progress is not part of the state), and the
   stored lines are for the bot's own loadouts, so with a pro loadout it places Apprentices / Bloonchippers (or
   nothing) where the human upgraded a Tack Tower or bought a Banana Farm. It never chose an upgrade in 26 acted
   upgrade positions. Pro opening placements of the Banana Farmer (`MonkeyFarmer`, rounds 0-1) are not in its action
   set; DUACHLE:place06 is the lottery Buccaneer.

## 6. What the yardstick cannot judge yet

* **Late game and deaths.** Fidelity falls with the round (86 % of positions in rounds 0-4, 8 % in 20-24, none after
  25) and no high-fidelity rush is a recorded kill: lethal recall, late-game defence and the endgame are out of
  reach until the replay reconstruction holds longer (the send queue model, the replay's tower-command / targeting
  references, the unknown seed, the powers below).
* **Planner decisions with pro loadouts.** The decision metrics mostly measure the line's step 0: they need the line
  chosen for the actor's loadout and its progress rebuilt from the board before "same tower / spot / rank" says
  anything about the planner. Candidate rows are macro actions (line step, eco send, collect), so "in candidates"
  only fires when the line's next step names the human's tower.
* **Reactions.** The kill finder's robust check uses its reaction sets, not the human's actual reaction; the gap
  shows up as false kills and as "held with reactions" vulnerability errors, but the yardstick does not yet replay the
  human's reaction in the fork (the recorded reaction is listed per position for that).
* **Belief.** The finders run on the exact rebuilt state (both fields known), as the D9 labeller does; the live bot
  runs them on its belief. The SearchPlayer reads only its Observation (B4a).
* **Powers and rules.** Attacker powers the recorded plan cannot express (Sabotage / Economy: PriceGouge, EcoNerf,
  EcoChoke), Play With Fire's self-sends, and the Speed rules' spawn timing (`fill_waves` uses the unscaled
  interval) are reported as causes, not modelled.
* **Trace records.** With `--all-rooms` the traced (non-pro) records replay their stored mirror inputs without the
  trace's frames; their fidelity check is weak (mirror `SetLives` / `SetCash`). `humanpos` remains the exact path for
  the traced matches.

## 7. Commands

```
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build                     # pro rooms -> positions/pro.jsonl
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py score --workers 4         # -> positions/pro_score_default.{json,md}
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build --rooms ceramic     # second line
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py score --rooms ceramic --workers 4
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py score --behaviour <name>   # another behaviour
python3 -I "<repo>/tools/venv_run.py" "<repo>" -m pytest -q tests/decision/test_pro_positions.py
```

Options: `build [--all-rooms | --rooms WORD] [--per-match N] [--matches ID ...] [--dataset DIR] [--out DIR]
[--no-resync]`; `score [--max-positions N] [--workers N] [--positions DIR] [--tag NAME]` (it replays in the mode the
build recorded in its header, `resync`). Rebuild after the overnight harvest adds records: `build` reads
`matches.jsonl` as it is; `score` rebuilds the states (one replay per match) and checks them against the stored
summaries (`state_diffs` in a row: a stale build or a changed engine).

## 8. Fidelity follow-up 2026-10-30 (branch `replay-fidelity`)

Goal: replay-file records rebuilt faithfully through round 25 without touching the engine's semantics. Per-match
replays and unit tests only (`docs/AGENT_RULES.md`); no score run, no match evaluation. Scratch scripts (session
scratchpad, not committed): `sendcmp.py` / `tsends.py` / `q.py` / `est.py` / `gt.py` (the queue races), `refs.py` /
`mov.py` / `oc.py` / `oc2.py` (the tower references), `rej.py` / `tc.py` / `table.py` / `binfo.py` (replays, tables),
`beevr*.py` / `selfsend.py` / `speed.py` (DUBEEVR), `reingest.py` (the replay files re-extracted into a scratch
dataset with this branch's extractor).

### a. `SendBloons queue_full`: a stamp-precision race, not the queue model

Side by side on DUCURTR (the PlayWithFire Lead_Club match) against its trace twin
`btdb_20261027_230913_interchange_Arena_m1` (DUAHLFW has one send, no race): the same sends in the same order
(2379 / 2587 vs 2378 / 2587, the extra one after the trace's end), the same bloonsets, the replay's stamps 2-35 ticks
before the trace's (the two clocks drift apart over the match). The first refusal, player 0's 8th BlueSpaced1 at
replay tick 2104: in the sim the receiver's queue then holds 5 waves and its head (the 3rd wave, 6 bloons 0.33 s
apart, 139 ticks) ends at 2110, so the sender's mirror test (`match.sends.queued_against`) refuses. The trace's
receiver queue shows the same 139-tick waves (heads 1701, 1839, 1978, 2117, ...) and takes that wave as the 6th in the
queue (`queue_pos` 5): the receiver never refuses, the sender's mirror (its own clock) had already dropped the head.
Between the first and the 8th send the replay's stamps are 411 ticks apart, the trace's arrivals 415: the replay's
stamps are short by the few ticks that decide a race that pros run at the first free tick (they hold the button).

Why the stamps are a few ticks off: `bloonsim.replay.parser` stamps a message at the relay's receive time mapped
through the offset of the sender's latest GT (the sender's clock), so each message keeps its own network jitter.
Against the trace twin, after removing the drift (median over +-10 sends), the residual is 3.7 / 1.3 ticks mean,
p95 18 / 3 ticks (players 0 / 1); smoothing the GT offsets (running min or median over 2-10 GTs, interpolated)
leaves 3.4 / 1.25 (p95 unchanged): the jitter is the event's own, not the GT's, so the parser was left as it is. Not
the cause: the queue size (`BloonSendQueueSize` 5 in Arena and Default), the queue model (the trace's wave durations
are the sim's), `propos.fill_waves` (only the finders' plans use it, never the replay). The trace records replay
without refusals only because spectator mode never runs the sender's queue test (a mirror's send arrives as event 18).

Fixes (no engine change): the resync mode (c) does not test the queue (as for a trace record), and the participant
replay (`--no-resync`) retries a send refused as `queue_full` on each following tick for up to
`propos.QUEUE_RETRY_TICKS` = 60 (`Recon.retried`, build info `queue_retried` / `queue_retry_failed`): on the 12 pro
matches 33 races, every one accepted within the window, no `queue_full` refusal left. With this and (b) the
participant replay still holds only 132 of the 425 positions (31 %, as before): the refusals were a symptom; the
matches still end early by lives and the first core refusal is still an upgrade short of cash downstream of the
leak / ledger drift (d).

### b. `no_such_tower`: aircraft commands, Overclock picks, Engineer sentries

* **TowerCommand** (DUSFVMK 2295, DUAFLPX 319, DUSDDCV): events 24 / 27 / 28 name the aircraft, a sub-tower id of the
  Heli Pilot's 15 message that is never built itself, and the mapping passed the replay's command names
  (`movement_position`, `flight_path`) that the sim does not know. Now (`bloonsim/replay/mapping.py` [air-ref] /
  [air-cmd]): the command names the placed tower (the sim acts on its first aircraft, `engine.subtowers
  .tower_command`); event 27 is the movement target relative to the tower (every Heli Pilot's first message is
  (0, -15), the build-time target `MOVE_TARGET_OFFSET_Y`) -> `move_target x y` in field coordinates; event 24's u32 is
  the flight-mode bit (DUSFVMK sends 8 LockInPlace, 32 Pursuit, 2 Patrol, 4 FollowPlayer) -> `flight_mode <name>`;
  event 28 -> `patrol` with the points taken as tower-relative (not verified: no traced match patrols). DUAFLPX: 319
  of 326 accepted; the 7 left name an aircraft whose tower the replay never shows built.
* **Overclock** (DUSFVMK 10): event 30's two "ids" are f32 bits, the picked tower's position relative to the Engineer
  (each of the 10 lands 0.0 px from one of the player's towers). It is the pick after the tap (event 25, ability index
  4) -> `UseAbility(engineer, 4, target_tower_id)`, the trace deriver's [seg-a] form ([overclock]; the record's
  `actions` row gets `target_tower`).
* **SetTargeting** (DUSFVMK 38): game ids 12650+ that no 15 message built, the Engineer's sentries (created by the
  engine). The sim's sentries have their own ids; matching them would need the sentries' creation order in the sim.
  Left refused (non-core: a sentry lives a few seconds).

The inputs change, so `REPLAY_EXTRACTOR_VERSION` is 2: `tools/build_dataset.py --check` flags every replay record
stale and the default build re-extracts them (the measurements below used a scratch dataset re-extracted from the
same 75 replay files).

### c. Resync: replay records in spectator mode with mirror inputs from their samples

`bloonsim.replay.record.mirror_inputs(rec)` rebuilds the spectator inputs the trace deriver emits from what a replay
carries: `HostStartRound(r)` at each round start (`rounds`), `HostRoundScheduled(r)` at every `HostStartingARound`
message (new record field `host_schedule`; a version-1 record: one per round start), `SetLives` at every event-9
change (exact: the owner's own value), `SetCash(cash, income)` at every GT sample of both players (~2 s). The
reconstruction (`propos.replay_record`, default `propos.RESYNC`; `build --no-resync` for the old participant replay)
plays a replay record in spectator mode with them, before the players' inputs of the same tick, with auto-collect on.
Nothing is refused for cash or a full queue (the game accepted it), lives are the record's, cash is reset every sample.

The fidelity check stays the measure, adapted so that the mirror inputs do not make it trivial: a cash sample is
compared with the sim's ledger as if not synced at that sample (the drift since the previous one, the +-15-tick
window on both sides; one income either way counts as the payout on the other side of the sample: the mirror pays
on the sim's own timer, whose phase is not the owner's), and the lives check is the field's own leaks: the lives the
sim's field leaked (`side.stats` leaked_rbe, which a mirror records but does not apply) over the 30 s before S
(`LEAK_WINDOW_S`) against the lives the record lost there, within the lives tolerance. A core input refused before S
still flags the position. The replay's own outcome per position (`sim_outcome`, the score's "engine" cause) is the
field's leaks over the window, capped at the lives held.

### d. Fidelity before / after (12 pro matches, the same 425 positions)

High-fidelity positions / positions by round (positions found the same way; scratch output dirs, `table.py`):

| build | 0-4 | 5-9 | 10-14 | 15-19 | 20-24 | 25-29 | 30+ | all | rounds <= 25 |
|---|---|---|---|---|---|---|---|---|---|
| before (merged `pro-yardstick`, participant) | 62/72 | 27/63 | 23/70 | 12/89 | 6/73 | 0/15 | 0/43 | 130/425 (31 %) | 130/372 |
| participant + (a) retry + (b) references (`--no-resync`) | 62/72 | 27/63 | 25/70 | 12/89 | 6/73 | 0/15 | 0/43 | 132/425 (31 %) | 132/372 |
| resync, without the one-income allowance | 64/72 | 20/63 | 45/70 | 46/89 | 35/73 | 3/15 | 15/43 | 228/425 (54 %) | 210/372 |
| **resync (this branch's default)** | 67/72 | 35/63 | 48/70 | 46/89 | 39/73 | 4/15 | 15/43 | **254/425 (60 %)** | **236/372 (63 %)** |

By kind (resync): rush 108/179 (was 51), leak 29/55 (15), place 61/95 (34), upgrade 56/96 (30); every high-fidelity
state natively forkable. No simulated match ends early any more (spectator lives are the record's). Reasons over
the 171 low-fidelity positions: the leak window 135 (the sim's field leaked a different number of lives than the
record lost over the 30 s before S), the cash drift 83; no core input refused before any position. Refused inputs
left (non-core): `TowerCommand invalid_argument` (a flight mode the sim says the aircraft lacks, DUSDDCV / DUSFVMK),
`SetTargeting no_such_tower` 38 (DUSFVMK's sentries), `TowerCommand no_such_tower` (aircraft of towers never shown
built). Per match low fidelity: DUAATBU 20/46, DUACGGB 6/30, DUACHLE 7/51, DUACMYR 5/30, DUAFLPX 11/37, DUAGFDM 9/30,
DUAXCUA 11/21, DUBEEVR 13/24, DUSCEPR 25/42, DUSDDCV 26/36, DUSFVMK 35/45, DUXLVOX 3/33.

Ceramic rooms (`--rooms ceramic`, the same 10 matches): before 43/56 | 2/47 | 6/42 | 1/57 | 0/53 | 0/27 | 0/33 =
52/315 (17 %), rounds <= 25 52/268; resync 46/56 | 17/47 | 17/42 | 32/57 | 30/53 | 16/27 | 20/33 = **178/315
(57 %)**, rounds <= 25 151/268 (rush 65/120, leak 19/35, place 48/80, upgrade 46/80; reasons: leak window 103, cash
81).

The goal "high fidelity through round 25" is met for most positions, not all: what is left is measured engine
disagreement (the field's leaks), not lost bookkeeping. The scores of section 4 were not rerun (the wave's one
evaluation; the coordinator).

### e. DUBEEVR (Speed + Play With Fire, round 1-2): an engine gap, not a mapping issue

The record: player 1 loses 17 lives in round 1 (ticks 1069-1334), player 0 29 in round 2 (1587-1768); one or two
Boomerangs each; 41 + 33 RedGroup1 / BlueGroup1 sends by tick 2400 (7 of player 1's before round 1). The replay of the
recorded inputs leaks nothing in either window, in the participant replay and in the resync mode alike.

* Not a mapping issue: the sends are the senders' own messages at their own stamps (in the resync mode none is
  refused; in the participant replay 5 of the pre-round-1 sends are refused as `send_locked`), and Play With Fire's
  second copy is not a message at all: each client makes it locally, so no mapping can add it.
* An engine gap: `Modes/PlayWithFire.mode` sets `BloonSpawnSendToSelf: true`; `bloonsim.data.rules` parses it
  (`bloon_spawn_send_to_self`) and nothing in the engine reads it, so a send never reaches the sender's own field.
  (`SpeedModifier` 0.4, the faster sends of the Speed rules, is applied: `engine.bloons`.)
* Its semantics are not known well enough to emulate: adding every send again as a send by the opponent at the same
  tick (resync mode, `selfsend.py`) still leaks 0 in rounds 1-2, because the copies then queue behind the opponent's
  waves (each field's sent queue reaches 15 waves by tick 1000 and 29 by 1800; the real queue is capped near 5 by
  the senders' mirror tests, and the game accepted all 74 sends). Whether the copy enters the sender's own queue,
  a separate one, or spawns at once is the open engine question (a Play With Fire trace with the field's waves and
  queue, e.g. DUCURTR's twin, can answer it). Reported, not fixed (`bloonsim/cpp/` and the engine untouched).
* The Economy power the plan cannot play (`SabotagePower_EcoNerf`, player 0 at 1089) changes eco, not leaks.

### f. Open

1. **Dataset rebuild (coordinator).** The dataset's replay records are extractor v1: `tools/build_dataset.py --check`
   now lists them stale; the default build re-extracts them (aircraft / Overclock inputs, `host_schedule`). The
   resync mode works on v1 records too (one reseed per round start) but keeps their refused aircraft commands. Then
   `pro_positions.py build` (and `--rooms ceramic`) and the wave's one `score` run; the positions files in the dataset
   were not rewritten by this branch (the numbers above are from scratch output directories).
2. **What the leak check still flags** is the engine with the humans' own play: the sim's field leaks where the record
   lost nothing (DUSFVMK's boss rounds, player 0 2797 lives over 30 s at tick 28200) or holds where the human leaked
   (Play With Fire, e). These are the yardstick's "engine" cause, now measured per window instead of ending the match.
3. **Cash between samples**: the mirror pays income on the sim's own timer, not the owner's phase (most first bad
   samples are one income, 250-270, either way; tolerated, see c). Aligning the sim's GiveCash timer to the record's
   payouts would make the state between two samples exact to the dollar; not done.
4. **Commands the sim refuses** (non-core, counted in `rejected_other`): `flight_mode` / `patrol` with a mode the sim
   says the aircraft does not have (`invalid_argument`, DUSDDCV 74), the Engineer sentries' targeting (b), redeploy
   and switch_hand (unsupported), and the patrol points' frame (taken as tower-relative, unverified).
5. **Cost**: a resync replay runs every match to its last position (no early end by lives): the 12 pro matches take
   400 s instead of 75 s (two other builds running beside it) (DUAATBU 53 656 ticks ~190 s, the Python engine with C++ hot loops).

## 9. The 285-match run (2026-10-31, behaviour `default`, code `ea06302`)

`pro_positions.py build` on the dataset of 2026-10-31 (285 pro-room matches, extractor 3): **9547 positions, 5439
high fidelity (57 %)**: rush 2226 / 4104, leak 647 / 948, place 1382 / 2247, upgrade 1184 / 2248; build 7432 s
(two other jobs running; the long tournament / ZOMG replays take 3 to 4 min each). Low-fidelity reasons: lives
(the sim's field leaked where the record did not, or the reverse) 3550, cash 1503, `no_such_tower` 56,
`PlaceTower not_in_loadout` 46 (new: a placed type outside the record's loadout, to be looked at), `max_tier` 14.
`score --workers 4` with the default cap of **200 positions** (of 5439; 141 matches; 477 s under load):

| question | n | tp | fp | fn | tn | precision | recall | accuracy |
|---|---|---|---|---|---|---|---|---|
| kill: robust kill vs recorded death | 41 | 1 | 4 | 0 | 36 | 0.20 | 1.0 | 0.90 |
| kill: no-reaction fork leaks vs recorded leak | 41 | 16 | 10 | 2 | 13 | 0.62 | 0.89 | 0.71 |
| vuln: breaks with the bot's reactions vs leaked | 98 | 31 | 4 | 40 | 23 | 0.89 | 0.44 | 0.55 |
| vuln: breaks without reactions vs leaked | 98 | 39 | 11 | 32 | 16 | 0.78 | 0.55 | 0.56 |
| vuln, rush positions (with reactions) | 49 | 12 | 4 | 10 | 23 | 0.75 | 0.55 | 0.71 |
| vuln, leak positions (with reactions) | 49 | 19 | 0 | 30 | 0 | 1.0 | 0.39 | 0.39 |

Kill lives error (no-reaction fork minus recorded): MAE 32.2, bias +25.2 (section 4: 16.3 / +13.5 on 12 matches).
The first recorded deaths are in the set now (1 true kill, 4 false kills: every false kill is a rush the defender
answered with 8 to 12 actions, section 5's cause). The vulnerability finder's recall with reactions stays low (0.44;
0.42 before): the "unclear" leaks are small early leaks (rounds 1 to 8, 8 to 38 lives) at `baseline` positions where
no rush was found; the bot's reactions hold what the human did not in the found cases.

| decisions | n | bot acted | same kind | same tower type | spot px median | timing delta s | human tower in candidates |
|---|---|---|---|---|---|---|---|
| place | 50 | 24 | 0.92 | 0.125 | 108 | 0.1 | 0.04 |
| upgrade | 50 | 31 | 0.13 | 0.23 | - | 1.0 | 0 |

Per room: kill lethal accuracy BFB 0.93 (14), BFB_Club 0.92 (12), ZOMG 0.85 (13); vulnerability accuracy 0.61 /
0.56 / 0.45; the planner's tower agreement 0.09 to 0.20 at placements (the bot plays its own line's towers: the pro
defaults of `behaviours/pro.json` + `loadout=map` are not scored here, `--behaviour pro` is the next score run).
**The 1000-position run** (`score --workers 6 --max-positions 1000`, 278 matches, 975 s under load, code `bc8c3e8`)
is the number to quote (the 200-position table above is its thin preview):

| question | n | tp | fp | fn | tn | precision | recall | accuracy |
|---|---|---|---|---|---|---|---|---|
| kill: robust kill vs recorded death | 198 | 1 | 22 | 4 | 171 | 0.04 | 0.20 | 0.87 |
| kill: no-reaction fork leaks vs recorded leak | 198 | 76 | 51 | 10 | 61 | 0.60 | 0.88 | 0.69 |
| vuln: breaks with the bot's reactions vs leaked | 486 | 151 | 37 | 198 | 100 | 0.80 | 0.43 | 0.52 |
| vuln: breaks without reactions vs leaked | 486 | 199 | 64 | 150 | 73 | 0.76 | 0.57 | 0.56 |
| vuln, rush positions (with reactions) | 244 | 59 | 37 | 48 | 100 | 0.62 | 0.55 | 0.65 |
| vuln, leak positions (with reactions) | 242 | 92 | 0 | 150 | 0 | 1.0 | 0.38 | 0.38 |

Kill lives error MAE 35.4, bias +32.6 (52 unjudged); 3 of the 4 lethal misses were cut by the fork horizon.
Decisions (249 each): place: bot acted 142, same kind 0.89, same tower type 0.23, spot 43.5 px median for the same
type, human tower among the candidates 0.08; upgrade: acted 139, same kind 0.16, same tower 0.27. Per room: kill
lethal accuracy BFB 0.89 (66), BFB_Club 0.86 (57), ZOMG 0.83 (60), tournament 0.93 (15); vulnerability accuracy
0.49 / 0.55 / 0.49 / 0.78; placement tower agreement 0.21 / 0.21 / 0.31.

Reading. (1) The kill finder's **robust kill** is a strong claim that pro defenders refute: 22 of 23 predicted
deaths were held by a human reaction (the frozen-defender fork wins by 33 lives on average). As a kill trigger it
is right when it fires only against an opponent who cannot react in time; the recorded reaction delays (B8) are
the missing input, not a finder bug. The **leak** question, the one the vulnerability side actually uses, holds
at 0.60 / 0.88. (2) The vulnerability finder misses 57 % of the leaks the pros took: most are small early leaks the
finder's rush enumeration does not propose at `baseline` positions (section 5's "unclear"), i.e. the finder is
conservative about what counts as a threat rather than wrong about the ones it finds (precision 0.80). (3) The
planner's placements agree with the pros on tower type 23 % of the time with the hand-built line; the same score
with `--behaviour pro` (pro book + per-map loadout + pro openings) is the comparison that matters next. Full
report: `game_data/datasets/real_matches/positions/pro_score_default.md` (not committed).

`score --behaviour pro --max-positions 1000` (same positions, 886 s): **every finder number identical** (the
behaviour file changes spot choice and targeting only; the finders never read the book), placements same tower type
0.232 as before and spot 45.5 px median against 43.5 px: at the human decision positions the pro book's spot is no
closer to the human's than the hand book's, on the 33 same-type cases. Two things limit this comparison: (1) the
yardstick seats a bare `SearchPlayer(scfg, behaviour)` (`propos.decision_position`) without `loadouts.follow`, so
the planner plays its own strategy line, never the pro line of the position's loadout; the pro openings are not
scored here until the seat resolves `Planner.line_for(map, towers)` for the recorded loadout (a small propos change,
open); (2) two decision positions raised `reactions.py` "own_field_sends head with an unknown first tick (interval
spawn modifier)" (`errors: 2`; a send whose first spawn tick is -1 in the belief's own-field view; open).
Full report: `positions/pro_score_pro.md`.

Limit (1) addressed on branch `yard-pro-seat` (2026-10-31): `score --follow-loadout` (`propos.score_decision(...,
follow_loadout=True)`) seats the SearchPlayer with the actor's recorded loadout (the position line's new `loadouts`
field, else the record's `players[actor].towers`, first three) through `loadouts.follow` on a `Planner` (one is
installed when the preset has none, also when the strategy already brings that loadout, so the pro line of `(map,
loadout)` is what plays); each decision row carries `loadout {towers, following, line}` (the planner's line source,
e.g. `pro:<map>/<key>`), a position without a loadout keeps the bare seat and is counted in the report's
`no_loadout`. The files are `<tag>_score_<behaviour>_follow.json` / `.md`; the default (off) reproduces the numbers
above. The full follow score is the coordinator's run.

*Follow score, 1000 positions, behaviour `default` (hand book), code `fac1e38`, 910 s on 5 workers
(`positions/pro_score_default_follow.md`), against the bare seat of §9:*

| seat | place: bot acted | same tower | human tower in candidates | spot px median (same tower) | upgrade: bot acted | same tower |
|---|---|---|---|---|---|---|
| bare (fixed loadout, meta line) | 142 / 249 | 0.232 | 0.084 | 43.5 | 139 / 249 | 0.266 |
| follows the loadout + pro line | 217 / 250 | 0.433 | 0.372 | 110 | 233 / 250 | 0.502 |

Playing the pro's loadout and the `(map, loadout)` pro line doubles the tower agreement at placements (0.23 to
0.43) and upgrades (0.27 to 0.50) and acts at 87 % of the human decisions instead of 57 %; the spot distance for
the same tower gets worse (43 to 110 px) because the line step places at the planner's slot with the hand book,
not at the pro's spot. The kill / vulnerability tables do not depend on the seat and are unchanged. Every decision
position had a loadout (`no_loadout` 0).

*Follow score with `--behaviour pro` (the pro book), same 1000 positions (`positions/pro_score_pro_follow.md`):*
place bot acted 216 / 250, same tower 0.435, human tower in candidates 0.372, spot median 106 px; upgrade
233 / 250, same tower 0.502. Identical to the hand-book follow seat within noise: once the seat plays a pro line,
the line's place steps decide the spot (the medoid's `slot`, resolved by the planner's layout), and the book is not
consulted, so the 110 px is a property of the lines, not of either book. Fix to make: a pro line's place step
carries the medoid's recorded (x, y) and the player places there (snapped to a legal spot), falling back to the
slot; then the follow seat should approach the bare seat's 33.7 px pro-book median.

*Spots fix landed (2026-11-01, lines rebuilt with the medoid's recorded spot and side, `pro-line-spots`; same 1000
positions, `--behaviour pro --follow-loadout`):* place bot acted 216 / 250, same tower 0.435, human tower in
candidates 0.372, **spot median 41.8 px** (was 106); upgrade 233 / 250, same tower 0.502. The spot distance fell
by 60 % with every other column unchanged, as the diagnosis predicted: the follow seat now places where the
recorded pro did whenever it places the same tower, and the remaining 42 px (vs the bare seat's 33.7 px) is the
one-member lines whose medoid is another match than the position's. Tower choice (0.435) is now the follow seat's
open column: it is the line's step order, not the spot.

## 10. The false robust kills, diagnosed (2026-11-01, branch `dec-kill-human`)

The 23 "robust kills" of the 1000-position run (§9; 1 true) and the recorded deaths, rebuilt once (the same resync
replay and `fork_base` as `score`), with two replays of the record over the kill fork's own horizon: the human's own
inputs (`human`), and the same with the defender's inputs from S dropped (`frozen`). Leaks are the field's leaked lives
(spectator mode), lives = the defender's at S.

| cause | n | positions (human / frozen leak vs lives) |
|---|---|---|
| (a) the human's reaction held (replay with the human holds, frozen dies) | 10 | DUDDXBF:rush08 (8/120 of 120: Buccaneer at 4 s), DUDOHMX:rush18 (0/616 of 150: Ninja + Sabotage at 22 s), DUDOLLS:rush07 (8/87: Dart + Boost at 3 s), DUDOSKS:rush19 (4/45 of 17), DUDOTOR:rush05 (0/3760: Dartling aim x30 + upgrades), DUDOKRY:rush22 (0/6328: Ace Ground Zero spam), DUDOYHT:rush14 (0/148 of 146: MonkeyAcid at 1.5 s, nothing else), DUEFPKC:rush09 (2/68 of 67), DUEKHAP:rush00 (0/156 of 145: heli move_target x54), DUEKVVV:rush05 (12/110 of 106: farm sell, Ace to Spectre, DamageBoost) |
| (c) the fork kills, the frozen replay holds | 5 | DUDLVRV:rush02 (143 of 150), DUEKGRF:rush28 (115 of 132), DUEKKHE:rush09 (4 of 6), DUEKBGX:rush12 (0, Engineer sentries), DUEKWHY:rush06 (0, Spike Factory) |
| (b) engine: the replay with the human's own inputs dies too | 4 | DUEKAUU:rush09, DUEFPVE:rush25, DUEKDSV:rush21, DUEKDTO:rush62 |
| (d) the record's window: the match ends / the death comes after the D5 window | 3 | DUAFLPX:rush14 (match over 226 ticks before the fork's death), DUDOKDK:rush40 (died 267 ticks after the fork's death: a real kill), DUEKFTC:rush31 (died 40 s later) |

The fit (`decision/humanreact.py`, `human_reactions.json`): pro defenders spent within the window in 95 % of 3245
rushes; first-spend delay p10 / p50 / p90 = 24 / 227 / 844 ticks (Blimp 9 / 174 / 800, RBG 60 / 382 / 1134);
upgrades 91 %, placements 72 %, eco sells 18 % (Rainbow 34 %), a defensive power when holding one 39 % (Rainbow 77 %),
abilities 14 % (Blimp 43 %), heli / aircraft commands 19 %, targeting 29 %.

Kill question re-scored on the same positions (the 52 rebuilt rush positions whose no-reaction fork killed or that
ended in a death; every other judged position keeps "not lethal" under any defender model), 198 judged:

| defender model | tp | fp | fn | precision | recall | reproducible (no b / d): precision / recall |
|---|---|---|---|---|---|---|
| D9 default (powers + sell-and-upgrade at the first spawn) | 1 | 22 | 4 | 0.043 | 0.20 | 0.062 / 0.25 |
| the player's (+ income, placements, lookahead, p10 72 ticks) | 1 | 16 | 4 | 0.059 | 0.20 | 0.083 / 0.25 |
| pro model, p50 class delay, min share 0.25 (`--kill-model human`) | 1 | 16 | 4 | 0.059 | 0.20 | 0.077 / 0.25 |
| pro model, p10 class delay | 1 | 15 | 4 | 0.062 | 0.20 | 0.091 / 0.25 |

Reading: the delay and the reaction kinds are not what the forks miss. In 7 of the 10 (a) cases the modelled defender
reacts sooner than the human and with more cash, and still dies: what saved the human is how the reaction was
executed (a heli flown onto the rush, Dartlings aimed at the blimp, MonkeyAcid placed where the rush is, a Ninja / Ace
bought where the model buys the loadout's cheapest tower). The recorded deaths the model calls fragile (DUEKDOX,
DUEKULT) died with almost no reaction (one upgrade + Lightning; none at all): the joint model's instant eco sell holds
them. Next: the execution reactions (`TowerCommand move_target` / `SetAimPoint` toward the lead rush bloon, the
human's own track spot from the catalogue), then the label window (fork horizon vs the D5 window) and the 5 (c) fork
fidelity cases.
