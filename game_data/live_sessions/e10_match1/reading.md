# E10 match 1: the bot's first real online match (2026-11-02)

The owner's go (2026-11-02 22:40, "sure do the one arena match"): one live online Battle Arena match in the lowest
arena, the bot playing, on the owner's account. Branch `e10-first-match`, `python -m bloonsim.live.run arena`
(session `20261103T041549Z-2f9c33`, logs in `game_data/live_sessions/e10_match1/`, trace
`traces/validation/btdb_20261102_231815_patch_Arena_m1.btrace`, the matchmaking dylib with
`BTDB_TRACE_ONLINE_FILE=1`). Sections 1-6 below are `tools/match_reading.py --session
game_data/live_sessions/e10_match1` verbatim; this part is the operator's reading on top of it.

## 0. What happened, in ten lines

1. 23:15:49 launch (matchmaking build, both typed-line locks given by `--accept-ban-risk`), main menu in 6 s, the
   events panel dismissed, Quick Play -> BATTLE ARENAS.
2. The carousel opened on its last view (dot 5); seven LEFT clicks to the first view (dot 1 lit); the left card
   matched the reference `nav_arena_7.png` exactly (logo difference 0.0): **Yellow Stadium**, entry 5 medallions.
3. Its entry box clicked 23:16:27; CLiNKMatchmakingScreen; an opponent in 58 s (`Player`, 14,779 medallions, 54 %).
4. **The lobby picks were lost**: CLobbyScreen opens with an intro animation (trophy + coins, no picker,
   `lobby_loadout.png`) and the five picker clicks + READY! landed during it (23:17:28-34). At 23:17:36
   (`lobby_wait.png`) the picker was up with three empty slots, READY! grey, 29 s on the clock; the clock ran out and
   the game gave us a random loadout: **Bomb, Spike Factory, Ace + Sniper** (the bot's table wanted Banana Farm,
   Glue, Dartling). Powers Monkey Glue, Eco Boost, Improved Boost. Map: the lobby showed Marsh with "Skip Map? x1";
   the match was on **patch** (the map was skipped).
5. 23:18:16 the match (CGameScreen + CGameHudScreen_Tablet + CBloonSpawningScreen_Tablet + CCannedChatScreen +
   **CRuleSetPopup** "FREE POWERUPS / USE WISELY"; `in_match_arena.png`). The guard accepted it (live online Arena,
   mode file matchmaking, typed line, local slot 0); calibration fallback `calib_tablet.json` -> patch, left side.
6. Round 1 (0:06-0:28): the bot placed nothing (no opening for this loadout; the pro line's steps want Wizard /
   Bloonchipper), and from t1679 it wanted eco sends (19 `SendBloons` refused at submit: the arena send panel is
   pending in the layout; not counted toward the caps).
7. The opponent sent RedGroup1 x12 in round 2 and x10 in round 3; first life lost t1885. The threat thinks saw it
   (break on BlueSpaced1, fix "new BombTower $550") and the bot issued four `PlaceTower BombTower` (t1922, t2044,
   t2287 at (126, 210); t2530 at (138, 102)), 114-229 ms from the frame to the first input.
8. **No tower ever appeared**: every click reached the game (`recorder.log` input 18-29, no `input_err`; the trace's
   player record shows the touches: down / up at game point (63.2, 341.3) = the shop card and (142.0, 210.3) =
   side point (126, 210) + the field's x offset 16), but nothing was placed.
9. Lives 150 -> 0 by t4155 (round 3, 1:09 of play): 130 lost in round 3 to Red x105 + Blue x13 with no tower; cash
   $3,400 unspent. Loss; the opponent kept 150 lives.
10. The game showed no CEndGameScreen but the rematch screen (CLobbyScreen alone, "Opponent declined", BACK:
    `end_loss.png`); the runner did not know it and waited 60 s, then stopped (exit 4); the coordinator's SIGTERM /
    the runner's quit ended the game (SIGTERM, `quit_done term`). Medallions 39,519 -> 39,514; losses 99 -> 100.

## 0b. Why the placements failed: the rules popup

The prime suspect is **CRuleSetPopup**: it is modal, it was up at match start (`in_match_arena.png`, 23:18:19, the
screen read at 23:18:16), and **nothing closed it**: the only inputs after the match started were the bot's shop and
field clicks (`recorder.log` input 18-29: (172, 687.5) and the field points; nothing near its X at (665, 177)). The
navigator's last screen read was at 23:18:19 and the bot's run reads no screen classes, so the popup's presence at
t1922 (23:18:48) is **not directly observed**; it was still up then unless it closes by itself. The trace rules out the
other two candidates of the reading's first fix: the click point was right (the touch landed at the side point
asked for, +16 field offset) and the gesture reached the game (touch states 3 -> 2 -> 8 -> 4 for each click, the same
as a hand's). The spot came from the bot's forks, where the engine placed the Bomb there (not checked against the
client's own placement mask). The verify
predicate is not the cause either: the trace has no new tower of ours at all.

## 0c. Latencies and the decision side

* Frame to first input: p50 115 ms, max 229 ms (n 4); no verified action, so no input-to-effect time.
* Loop: 68 decisions in 98 s of wall time (68 s of trace; the loop's `behind_real_time` flag set), frame age p50
  57 ms / p95 118 ms, think p95 11 ms, threat think runs p50 93 ms / p95 273 ms, send to decision p50 87 ms.
* Perception: 0 of 44 decision rows differ from the trace. One rush event opened (t2896), reaction delay 163 ticks.
* The run ended by "no frame for 30 s" (the ring's match-ended flag never came; `recorder.log` has no `ended` line
  for match 1), 1:40 after the loss.

## 0d. The arena HUD (`in_match_arena.png`, window points of the 1089 x 770 window; unconfirmed until clicked)

* Shop cards (as practice): x 170 / 247.5 / 325 / 402.5, icon y 670, price y 710 (Bomb $550, Spike $500, Ace $850,
  Sniper $350). Under each card a red square button at y ~745 (unknown: not clicked).
* Cash $ (565, 666), income (565, 702), "Quit?" flag (495 icon / 555 label, 745).
* Powers at the top, three circles x3 each: power 0 (Monkey Glue) (482.5, 87.5), power 1 (Eco Boost) (547.5, 122.5),
  power 2 (Improved Boost) (607.5, 87.5). The practice HUD has them elsewhere: the tablet layout's `power:0..2` do
  not fit the arena.
* **The send panel** (CBloonSpawningScreen_Tablet, bottom-right, always open): a 4 x 2 grid of bloon-tier tiles,
  column centres x 697.5 / 762.5 / 827.5 / 892.5, row centres y 680 / 737.5, tile about 55 x 52 pt; locked tiles
  show their unlock round (2 / 4 / 6 / 8 in both rows on page 1). Left chevron (650, 710), right chevron (935, 710)
  page the grid. Camo: label (992.5, 662.5), count box "12" (992.5, 692.5); Regen: label (992.5, 720), count box "8"
  (992.5, 751): click target assumed the pair's centre, camo (992, 678), regen (992, 736). Which bloonset each
  tile is (the order and the pages) needs a shot with the tiles unlocked.
* The rules popup: close X (665, 177); "Don't show again" checkbox (667, 625).
* Opponent's lives top-right (977, 46).

## 0e. The fixes for match 2, in order

1. **Close every popup at match start before the bot gets input** (done on this branch, `practice.Navigator.
   close_rules_popup`): any class ending in `Popup` in the game subtree; its close button by the game's art when the
   frame is visible, else the rules popup's X (665, 177); two clicks at most per popup, logged (`rules_popup`), shot
   `in_match_rules_popup.png`. Not yet done: a watcher during the bot's run (the runner reads no screen classes once
   the bot plays; a popup that opens mid-match is not seen).
2. **The arena lobby's picks after the intro** (done, `Navigator.wait_picker`): wait until the "Choose Towers" panel
   is up (`practice.picker_visible`: the panel's mean blue >= 120; 164.6 on `lobby_wait.png`, 39.7 on
   `lobby_loadout.png`), at most 20 s; blind, a fixed 10 s. The picker itself is the practice one (`lobby_wait.png`
   page 0 = practice page 0). Also done: the rematch screen after the match is left by its BACK (71, 708)
   (`Navigator.postmatch`), the end shot saved before.
3. **The send panel** into the tablet layout from the measurements of 0d, marked unconfirmed (another branch).
   Until then the bot plays defence only and its eco sends are refused at submit (uncapped `pending` rows).

Further, from the reading: the loadout table's own towers matter (with a random loadout the bot had no round-1
placement at all); the runner should end on the match's lives reaching 0 (it waited for the ring's ended flag).

Shots saved in `screen_calibration/lobby/`: `lobby_loadout.png` (the lobby's intro, no picker), `lobby_wait.png`
(the picker, empty slots, READY! grey, the map "Marsh" with Skip Map?), `in_match_arena.png` (the arena HUD under the
rules popup), `end_loss.png` (the rematch screen, copied from the runner's `unknown_CLobbyScreen_232059.png`).
Battles TV replay id: none in the trace (the recorder's header carries none; the room record is empty, crc
0x442c3ccdc342d99a).

## Match reading: btdb_20261102_231815_patch_Arena_m1 (tools/match_reading.py)

### 1. Match

* Map **patch**, mode Arena (Default), arena room not recorded, kind private.
* Us: slot 0 `PLAYER`, left side: BombTower, SpikeFactory, MonkeyAce, SniperMonkey; powers TrackPower_MonkeyGlue, EconomyPower_EcoBoost, BloonPower_ImprovedBoost.
* The opponent: slot 1 `PLAYER`, right side: MonkeyApprentice, GlueGunner, SuperMonkey, CobraMonkey; powers TowerPower_Boost, TrackPower_RedHotSpikes, BloonPower_Boost.
* Result for us: **loss** (final lives 0 vs 150, ended by lives); rounds reached 3; duration 1:13 (4357 ticks).
* Battles TV replay id: none in the trace.
* Session `20261103T041549Z-2f9c33` (arena), armed, stop: no frame for 30 s; logs: latency `lat.jsonl`, decision `dec.jsonl.gz`, actuation `act.jsonl`.

### 2. Round by round

Lives at the round's end, cash and income at its start, the board at its end (type path0-path1), the sends made that round, lives lost that round and the bloons that leaked (us / opponent).

| round | start | lives us | lives opponent | cash us | cash opponent | income us | income opponent | board us | board opponent | sends opponent | sends us | lost us (leaked) | lost opponent (leaked) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0:06 | 150 | 150 | $900 | $900 | 250.0 | 250.0 | - | MonkeyApprentice 0-0 | - | - | 0 | 0 |
| 2 | 0:28 | 130 | 150 | $1,650 | $1,150 | 250.0 | 250.0 | - | GlueGunner 2-0; MonkeyApprentice 0-0 | RedGroup1 x12 ($300) | - | 20 (Red x20) | 0 |
| 3 | 0:49 | 0 | 150 | $2,650 | $1,094 | 250.0 | 262.0 | - | GlueGunner 2-0; MonkeyApprentice 0-0 | RedGroup1 x10 ($250) | - | 130 (Red x105, Blue x13) | 0 |

Slot(s) 1 are mirrors in this trace (network copies): their cash is a lagging copy and their leaked bloons are approximate or missing (the copies are removed by network sync before the exit, the lives arrive by event).

### 3. The bot's actions

23 actuation rows.

| kind | ok | failed | refused | plan error | reasons |
|---|---|---|---|---|---|
| PlaceTower | 0 | 4 | 0 | 0 | failed: verify failed: tower_placed BombTower at 126.0,210.0 (3); failed: verify failed: tower_placed BombTower at 138.0,102.0 (1) |
| SendBloons | 0 | 0 | 0 | 19 | plan error: pending: layout 'tablet': button 'send_panel' is pending (not measured yet) (19) |

* Latency, frame to first input: n 4, p50 115.0 ms, p90 229.0 ms, max 229.0 ms.
* Latency, first input to the verifying frame: n 0.
* Latency, frame to the verifying frame: n 0.

Every action that was not ok:

| tick | round | kind | status | reason | action |
|---|---|---|---|---|---|
| 1679 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 1740 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 1801 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 1861 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 1922 | 2 | PlaceTower | failed | verify failed: tower_placed BombTower at 126.0,210.0 | PlaceTower(tower='BombTower', x=126.0, y=210.0) |
| 2044 | 2 | PlaceTower | failed | verify failed: tower_placed BombTower at 126.0,210.0 | PlaceTower(tower='BombTower', x=126.0, y=210.0) |
| 2287 | 2 | PlaceTower | failed | verify failed: tower_placed BombTower at 126.0,210.0 | PlaceTower(tower='BombTower', x=126.0, y=210.0) |
| 2348 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 2410 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 2470 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 2530 | 2 | PlaceTower | failed | verify failed: tower_placed BombTower at 138.0,102.0 | PlaceTower(tower='BombTower', x=138.0, y=102.0) |
| 2591 | 2 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 2958 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3019 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3080 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3202 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3570 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3632 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3693 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 3816 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 4184 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 4244 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |
| 4305 | 3 | SendBloons | plan error | pending: layout 'tablet': button 'send_panel' is pending (not measured yet) | SendBloons(bloonset='RedGroup1', camo=False, regrow=False) |

### 4. The moments that mattered

| moment | round | first tick | what | cost | lives before | lost | died | first defensive response |
|---|---|---|---|---|---|---|---|---|
| leak00 (fatal) | 1 | 1585 (0:26) | leak episode | $550 | 150 | 150 | yes | - |
| rush00 | 2 | 2364 (0:39) | RedGroup1 x12 | $300 | 136 | 136 | yes | none |

**leak00** (round 1, 0:26, lost 150, died): 40 decision rows from 30 s before to the end of its window.

* t1679 threat think, 89 forks: armed buy:new:BombTowe; break:11xBlueSpaced1\|allout:broken (7 failing) -> early-defence accept: no plan beyond tolerance and affordable [classes react:7]
* t1922 threat think, 85 forks: armed none; break:13xBlueSpaced1\|allout:broken (8 failing) -> fix new:BombTowe $550 held=False [classes preempt:8]
* t2166 threat think, 85 forks: armed none; break:12xBlueSpaced1\|allout:broken (8 failing) -> fix new:BombTowe $550 held=False [classes preempt:8]
* t2410 threat think, 104 forks: armed none; break:9xBlueSpaced1\|allout:broken (10 failing) -> fix new:BombTowe $550 held=False [classes hold_by:2 preempt:8]
* t2652 threat think, 104 forks: armed none; break:9xBlueSpaced1\|allout:broken (10 failing) -> no fix [classes hold_by:2 preempt:8]
* t2896 event think, 90 forks: armed none; break:10xBlueSpaced1\|allout:broken (9 failing) -> no fix [rush event t2896] [classes field:1 preempt:8]
* forks: 1114, verdicts {'broken': 923, 'held': 11, 'None': 92, 'dead': 88}, earliest break tick 1884 (the match's first lost life: 1885)
* defensive actions in the window: 4 (0 verified before the first lost life); not ok: 4
* emitted: eco_send:eco:RedGroup1 x16, fix:fix:new:BombTowe x3, reaction:react:PlaceTower; licences: eco no_hold x16, fix held x3, react armed

**rush00** (round 2, 0:39, lost 136, died): 44 decision rows from 30 s before to the end of its window.

* t1679 threat think, 89 forks: armed buy:new:BombTowe; break:11xBlueSpaced1\|allout:broken (7 failing) -> early-defence accept: no plan beyond tolerance and affordable [classes react:7]
* t1922 threat think, 85 forks: armed none; break:13xBlueSpaced1\|allout:broken (8 failing) -> fix new:BombTowe $550 held=False [classes preempt:8]
* t2166 threat think, 85 forks: armed none; break:12xBlueSpaced1\|allout:broken (8 failing) -> fix new:BombTowe $550 held=False [classes preempt:8]
* t2410 threat think, 104 forks: armed none; break:9xBlueSpaced1\|allout:broken (10 failing) -> fix new:BombTowe $550 held=False [classes hold_by:2 preempt:8]
* t2652 threat think, 104 forks: armed none; break:9xBlueSpaced1\|allout:broken (10 failing) -> no fix [classes hold_by:2 preempt:8]
* t2896 event think, 90 forks: armed none; break:10xBlueSpaced1\|allout:broken (9 failing) -> no fix [rush event t2896] [classes field:1 preempt:8]
* forks: 1114, verdicts {'broken': 923, 'held': 11, 'None': 92, 'dead': 88}, earliest break tick 1884 (the match's first lost life: 2375)
* defensive actions in the window: 4 (0 verified before the first lost life); not ok: 4
* emitted: eco_send:eco:RedGroup1 x19, fix:fix:new:BombTowe x3, reaction:react:PlaceTower; licences: eco no_hold x19, fix held x3, react armed

* Rush events the bot opened: 1; rushes against us without one: 0.
* Sends the bot wanted but could not make (SendBloons plan errors, the arena send panel still pending in the layout): 19 (pending: layout 'tablet': button 'send_panel' is pending (not measured yet) x19).

### 5. The sim's view

* Replayed 8310 frames (up to trace tick 4155) with the trace's derived inputs; not compared: s1:player.cash, s1:player.income, s1:player.global_cd. sim ended at tick 4155 (result MatchResult(winner=1, reason='lives', tick=4154, round=3)) before trace tick 4156.
* Slot 0 (us): first divergence t1433 (0:24) timers[0].threshold real 22.67498779296875 sim 4.0; lives timeline: diverges at t2998 (0:50): real 130 sim 128.
* Slot 1 (the opponent): first divergence t1673 (0:28) round.round real 1 sim 2; lives timeline: reproduced.
* The bot's fork field t2896#577 (10xfield\|seen): predicted 19 lives lost, recorded 18 (flagged opponent_wave)
* The bot's fork field t2896#586 (10xfield\|seen): predicted 19 lives lost, recorded 18 (flagged opponent_wave)
* The bot's fork field t2896#587 (10xfield\|seen): predicted 19 lives lost, recorded 25 (flagged opponent_wave, our_actions)
* The bot's fork field t2896#588 (10xfield\|seen): predicted 19 lives lost, recorded 18 (flagged opponent_wave, our_actions)
* The bot's fork field t2896#589 (10xfield\|seen): predicted 19 lives lost, recorded 18 (flagged opponent_wave, our_actions)
* The bot's fork field t2896#590 (10xfield\|seen): predicted 19 lives lost, recorded 20 (flagged opponent_wave, our_actions)

### 6. Classification

The fatal moment: **leak00** (round 1, 0:26, lost 150, died). Class: **actuation**.

* t1922 PlaceTower failed: verify failed: tower_placed BombTower at 126.0,210.0 (3 times, t1922-t2287); the trace shows no placement of ours within 10 s after any (the click never landed)
* t2530 PlaceTower failed: verify failed: tower_placed BombTower at 138.0,102.0; the trace shows no placement of ours within 10 s after any (the click never landed)

The checks, in chain order (perception, actuation, verdict, strategy: the earliest with evidence is the class):

* perception: 0 of 44 decision rows differ from the trace (lives / cash / board / round); 0 rush(es) without an event
* actuation: 20 action(s) in the fatal window, 20 not ok (evidence found)
* verdict: 10 threat think(s) in the fatal window (0 judged safe with forks, 0 answered safe without a fork)
* strategy: round 1 start: income 250.0 vs the opponent's 250.0, cash $900 vs $900, board spent $0 vs $0 (0 vs 0 towers); buys over the match (placements + upgrades): 0 vs the opponent's 4

**First fix:** PlaceTower failed: verify failed: tower_placed BombTower at 126.0,210.0: find why (the calibration point, the click gesture or the verify predicate) and re-run the dry chain `bloonsim.live.run replay <trace> --calib <calib>` until it has no failure.
