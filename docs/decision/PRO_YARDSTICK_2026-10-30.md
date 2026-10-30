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

Options: `build [--all-rooms | --rooms WORD] [--per-match N] [--matches ID ...] [--dataset DIR] [--out DIR]`;
`score [--max-positions N] [--workers N] [--positions DIR] [--tag NAME]`. Rebuild after the overnight harvest adds
records: `build` reads `matches.jsonl` as it is; `score` rebuilds the states (one replay per match) and checks them
against the stored summaries (`state_diffs` in a row: a stale build or a changed engine).
