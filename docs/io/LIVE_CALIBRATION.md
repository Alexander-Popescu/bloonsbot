# Live calibration runbook (real client, macOS)

These are the first steps of the screen layer against the real Bloons TD Battles 1 client (Steam, v6.24). Steps 1–6b
only **read** the screen; 6b is the recording plan for measuring perception and latency offline. Real input (step 7) happens only in **offline modes**: the tutorial, or a solo match
against nobody. **Never use it in an online match** until it has been tested offline. Design and accuracy are in
[README.md](README.md).

Run every command from the repository root with the project's venv Python, written below as `python`:

```
.venv/bin/python -m bloonsim.screen <command> ...
```

Keep everything you produce in `screen_calibration/` (git-ignored: screenshots and layouts of the real client stay
local).

## 0. Prerequisites

* `game_data/` and `assets_local/` are extracted (map art, HUD sprites, fonts), as for the bloonsim UI.
* The game runs **windowed** at a fixed size. Don't resize or move the window between calibrating and running; if
  you do, recalibrate. The window must be fully on one screen and not covered by anything.

## 1. macOS permissions

In System Settings › Privacy & Security, grant both of these to the app that runs Python (Terminal, iTerm, or your
IDE), then restart that app:

* **Screen Recording**: needed for capture. Without it, captures come back blank or show only the desktop.
* **Accessibility**: needed for posting mouse and keyboard events (step 7 only).

Check:

```
python -m bloonsim.screen doctor
```

`python -m bloonsim.screen doctor --request` first shows the two system dialogs, which lists the host app (the app at
the top of the process tree, e.g. iTerm2 when Claude Code runs inside it) under Privacy & Security so only the
toggles remain; Screen Recording takes effect after that app restarts, Accessibility at once.

This prints `screen recording allowed`, `accessibility allowed` and the game window it found. If no game window is
found, it lists the windows it can see. If the game's owner/title isn't matched, note it: `GAME_OWNER_HINTS` in
`bloonsim/screen/backends.py` needs it.

## 2. One screenshot

Start a match (tutorial or offline) and wait until both fields and the HUD are visible, ideally with a few towers and
bloons. Then:

```
python -m bloonsim.screen capture --out screen_calibration/shot1.png
```

This uses `CGWindowListCreateImage`, which Apple deprecated in macOS 14/15. If the image is blank or the call fails,
use the CLI fallback (much slower) and report it:

```
python -m bloonsim.screen capture --cli --out screen_calibration/shot1.png
```

Open the PNG and confirm it shows the game window only, at full resolution (twice the window's point size on a
Retina screen).

## 3. Field calibration

Replace `park` with the map you're on (the `assets_local/maps/<name>` folder name):

```
python -m bloonsim.screen calibrate --frame screen_calibration/shot1.png --map park --layout tablet \
    --backing-scale 2 --out screen_calibration/calib.json --overlay screen_calibration/overlay1.png
```

`--backing-scale` is the frame's px per window point (2 on a Retina screen). It is stored in the calibration's
window (size in points, scale); `live.run` keeps the scale when it moves the window and refuses a window of another
size ("recalibrate"). Without it a Retina frame's clicks land at twice the distance.

Check the printed JSON:

* `field_scores`: both should be above about 0.6. Low scores mean the wrong map, a covered field, or a client that
  draws the map differently from the extracted art. In a practice match the opponent's field is covered by DO NOT
  CROSS tape: the `tablet` layout (option `mirror_missing_field`, or `--mirror-missing-field`) then places it at the
  mirror image of ours about the frame centre and flags `"right_mirrored": 1.0` (on `in_match.png` our field's
  right edge lies on the frame centre to 0.4 px, and the mirrored track lines follow the dark track under the tape).
* `px_per_unit`: should be the same for both fields (calibration refuses if they differ by more than 2 %).

Then check `overlay1.png`. The two field rectangles (yellow) must sit exactly on the playfields, and the route
lines (cyan) must follow the track. Anchors are green when found and red when not; text boxes are orange and
buttons blue. An offset of even 2–3 px here means misplaced clicks later.

**Which side is ours.** By default the bot's side is the **screen-left** field. If the client shows our field on
the right, pass `--side right` (the map side we play, not the screen position). `my_map_side` in the output must be
the side our towers are on.

## 4. HUD layout

**The `tablet` layout (measured 2026-11-02, branch `live-layout`).** The Steam client's match uses the tablet HUD
(CGameScreen + CGameHudScreen_Tablet + CTowerSelectionScreen_Tablet + CIncomeBoostScreen_Tablet; a selected tower
adds CTowerUpgradeScreen_Tablet, Set Target adds CManualTargetScreen). `bloonsim.screen.layout.tablet_layout()`
(`--layout tablet`) was measured on the practice frames in `screen_calibration/lobby/` (git-ignored; 2178 x 1540 px =
the 1089 x 770 pt window with its title bar, backing scale 2): `in_match.png` (map mondrian, trace
`btdb_20261102_210538_mondrian_Training`; nothing selected) and `in_match_mortar_target.png` (a Mortar selected).
The rects are written in that reference frame's px in the code, so they can be checked on the PNG.

| element | frame px centre | window pt | layout key / anchor |
|---|---|---|---|
| our field (left half) | top-left (161.2, 56.5), 3.867 px per unit | | geometry (NCC 0.74) |
| shop cards (loadout order) | (344, 1375) (496, 1375) (652, 1375) (806, 1375) | (172, 688) (248, 688) (326, 688) (403, 688) | `shop:0..3` / hourglass |
| tower panel: Sell $600 | (745, 1402) | (372, 701) | `sell` / hourglass |
| tower panel: Set Target | (583, 1475) | (292, 738) | `aim`, `target` / hourglass |
| upgrade buy buttons | (1547, 1424) (1953, 1424) | (774, 712) (977, 712) | `up:0`, `up:1` / hourglass |
| tier pips (4 per path) | y 1492-1519 under each current-tier box | | `upgrade_cells` |
| Income Boost +2/+15/+70/+700 | y 1435, x 1389 / 1585 / 1783 / 1981 | y 718 | `income_boost:0..3` (practice) |
| Quit? | (1070, 1495) | (535, 748) | `quit` / quit_flag |
| powers (left, centre, right) | (965, 170) (1090, 250) (1215, 170) | (483, 85) (545, 125) (608, 85) | `power:0..2` |
| cash / income / timer | (1120, 1339) / (1105, 1415) / (1127, 1266) | | texts / cash_icon, hourglass |
| lives / round | (286, 92) / (1089, 152) | | texts (field-relative) |

Anchors: the centre panel's `hourglass_icon` (sprite scale 1.2, NCC 0.92), `cash_icon` (1.45, 0.90) and
`quit_flag` (0.5, 0.92); the bottom row moves with them, the top row (lives, round, powers) with the field. Texts
read with `oetztype_30_black_stroke` at size 0.75 (Sell at 0.65) and the words ("Set Target", "Income Boost") with `oetztype_22_black_stroke` at 1.0: on the three in-match frames cash, income, lives, round,
timer, sell value and the targeting word all read right (`tests/screen/test_screen_tablet.py`). The upgrade panel
counts as closed while the "Income Boost" title is visible (`upgrade_closed_probe`). Options: `place_mode` click
(shop card, then the field: the practice route placed its Mortar so), `use_hotkeys` false (unconfirmed),
`deselect` escape (the practice route: Escape deselects; the aim screen closes on a field click).

The practice calibration was built with the command of §3 and is the file `live.run --calib` loads:

```
python -m bloonsim.screen calibrate --frame screen_calibration/lobby/in_match.png --map mondrian --layout tablet \
    --side left --backing-scale 2 --out screen_calibration/calib_tablet.json
```

It is valid for any practice map at this window size: the HUD does not depend on the map, and the field geometry
of riverside (`in_match_mortar_aim_screen.png`) differs by about 1 px; `live.run` still checks the map name
(`check_calibration`), so recalibrate on the match's map (one screenshot) or pass that map's frame.

**Still pending (`pending_buttons`, refused by the planner with a PlanError):** the arena HUD's bloon send panel
(`send_panel`, `send:<BloonSet>`, `toggle:camo`, `toggle:regrow`; in practice that corner is the Income Boost
panel, and the arena's closed-panel probe is unknown too), `ability` / `withdraw`, and the power faces' cooldown
look (`power_faces` empty: the readers report no power state). **Unconfirmed:** the targeting button of a tower
without Set Target (assumed in the same box), the power index order (left, centre, right), the hotkeys. One arena
screenshot with nothing selected and one with the send menu open settle the send panel; the same table and the
reference-frame convention extend `tablet_layout()`.

**Other clients / window sizes (the manual procedure).** For a HUD that is not measured yet, start from
`live_guess` (a guess: anchors searched over the whole frame; `anchors_found` and `anchor_scores` in the output) or
from `tablet`, and edit a copy:

1. Write the layout out as an editable file:
   ```
   python -c "from bloonsim.screen.layout import live_guess_layout as g; g().save('screen_calibration/layout_live.json')"
   ```
2. Edit `screen_calibration/layout_live.json`. Every rect is `[x, y, w, h]` in **canonical px** (2 per game unit).
   It is measured from the top-left of the screen-left field, or from the anchor's top-left when the entry names an
   `anchor` / `button_anchor`. To convert, measure in the screenshot (frame px) and multiply by the printed `k`
   (canonical = frame px × k), relative to the field origin `field_origin_canon` of the screen-left side. Things to
   set:
   * `texts.cash`, `lives`, `income`, `round`: tight boxes around each number. `size` is the font scale (1.0 =
     the BMFont's native size at 2 px/unit). Fonts are `oetztype_30_black_stroke` and `oetztype_22_black_stroke`.
   * `buttons`: `shop:0..3`, `up:0`, `up:1`, `sell`, `target`, `power:0..2`, `send_panel`, `toggle:camo`,
     `toggle:regrow`, `send:<BloonSet>` for every send you want to use.
   * `upgrade_cells`: the tier pips per path, if the client shows them. `power_faces`: the icons where the cooldown
     overlay is drawn. `upgrade_closed_probe`: a text that is visible only while no tower is selected.
   * `options`:
     * `use_hotkeys`: true if the hotkeys work (`1`–`4` shop, `5`–`7` powers, `,` `.` upgrade, Backspace sell, Tab
       targeting).
     * `place_mode`: `click` (click the shop, then the field) or `drag`.
     * `send_panel_always_open`.
     * `deselect`: `none`, `escape` (only if Escape doesn't open the pause menu) or `click_empty` with an
       `empty_point`.
     * `toggle_label`, `power_overlay_redness`: probe tuning for the toggles and the cooldown overlay.
   * Set `provisional` to false once everything is confirmed.
3. Recalibrate with the edited layout and check the overlay again; every text box and button is drawn on it:
   ```
   python -m bloonsim.screen calibrate --frame screen_calibration/shot1.png --map park \
       --layout screen_calibration/layout_live.json --out screen_calibration/calib.json \
       --overlay screen_calibration/overlay2.png
   ```
4. Check the readers on the screenshot (fill in your real loadout):
   ```
   python -m bloonsim.screen read --calib screen_calibration/calib.json --frame screen_calibration/shot1.png \
       --loadout DartMonkey,TackTower,BananaFarm
   ```
   Round, cash, income and lives must match the screen. Repeat with screenshots that have a tower selected (upgrade
   panel open), a power on cooldown, and the send menu open.

## 5. Dry run (no input)

This prints the exact clicks and keys (screen points) that would be sent, without sending anything:

```
python -m bloonsim.screen dryrun --calib screen_calibration/calib.json --frame screen_calibration/shot1.png \
    --loadout DartMonkey,TackTower,BananaFarm \
    --action PlaceTower:DartMonkey:60:200 --action SendBloons:RedGroup1 --action UpgradeTower:1:0
```

Field coordinates are side units (0–240 × 0–320 of our field). To check a point, hover the mouse there: the
screen point (in macOS points, origin at the top-left of the main display) must land on the intended button or
field spot.

## 6. Live reading (no input)

```
python -m bloonsim.screen live --calib screen_calibration/calib.json --loadout DartMonkey,TackTower,BananaFarm \
    --seconds 60
```

This runs the estimator at 10 Hz for 60 s and prints a summary every second: round, cash, lives, bloon counts per
side, opponent towers, opponent cash and income bounds, powers, per-stage timings and flags. It ends with the
loop rate, the observation latency (capture → Observation: mean, p50, p90, p95, max per stage) and the
`reaction_delay_ticks` it implies. Add `--latency-log screen_calibration/latency_<map>.jsonl` to keep one line per
frame. The command only reads (`live.py` pipeline, capture on its own thread, no executor).

* `timings ms`: the total should stay under 100. The first frames are slower while the worker processes start.
* `age ... ms` on each line is the latency of that frame. On the synthetic loop it is about 110–140 ms.
* `side_mismatch`: if true, recheck step 3 (`--side`).
* `cash_disagreements`: if it climbs, the cash box or OCR size is off.
* If the window size changed since calibration, the command refuses: recalibrate.

## 6b. Recording plan (read-only)

These recordings let us fix the layout, measure perception against hand labels, and measure capture and
observation latency on the real client, all offline afterwards. Nothing here sends input. `tools/record_frames.py`
only calls the capture classes, and a test checks that it contains no input calls.

**Where to record.** The best source is **Battles TV replays** (spectating needs no input from the bot). Both
fields are busy and the opponent's towers are real. Your own offline or solo matches are second best: you play by
hand while the tool records. Use the three maps the decision layer is evaluated on first: `park`, `the_rift` and
`hydro_dam`. Then, if time allows, the other competitive maps: `offside`, `shipwreck`, `mine`, `interchange`.

**Command form** (repo root, the venv Python as above). Each clip goes into its own directory:

```
python tools/record_frames.py --list-windows                     # once: the game window must be found
python tools/record_frames.py --out screen_calibration/rec/<map>/<clip> --map <map> --side <left|right> \
    --label "<what is on screen>" --seconds <s> --hz <hz>        # or --frames N for stills
```

`--side` is the map side of the player whose view this is (in a replay: the player shown on the screen-left
field, normally `left`). Note the round and anything unusual in `--label`.

| # | clip name | when | settings | frames | what it is for |
|---|---|---|---|---|---|
| 1 | `s1_idle` | before round 1, nothing selected | `--frames 1` | 1 | field calibration, HUD numbers and anchors |
| 2 | `s2_panel` | a tower selected (upgrade panel open; own match only) | `--frames 1` | 1 | panel layout: pips, sell value, targeting word |
| 3 | `s3_send` | send menu open, camo and regrow off (own match only) | `--frames 1` | 1 | send cells: live, unaffordable, locked |
| 4 | `s4_toggles` | send menu open, camo and regrow on (own match only) | `--frames 1` | 1 | toggle states |
| 5 | `s5_power` | a power just used, on cooldown (own match only) | `--frames 1` | 1 | cooldown overlay |
| 6 | `c1_early` | rounds 3–6, a few spaced bloons | `--seconds 20 --hz 5` | 100 | perception on easy frames, tower identification |
| 7 | `c2_mid` | rounds 12–16, grouped sends, camo / regrow | `--seconds 20 --hz 5` | 100 | perception on overlapping groups and variants |
| 8 | `c3_late` | round 22 or later, Ceramics and MOAB-class | `--seconds 20 --hz 5` | 100 | perception on dense frames and blimps |
| 9 | `c4_boost` | late round with Bloon Boost or replay at 2x, if possible | `--seconds 10 --hz 10` | 100 | tracking at 2x, capture rate under load |
| 10 | `t1_timing` | any moment | `--seconds 10 --hz 30` | about 300 captures (most images dropped) | capture time and maximum capture rate (`capture_ms` in `index.jsonl`) |

That is about 500 saved frames per map, about 1.5 GB of PNG (full window, Retina). For the three first maps it
is about 4.5 GB, all in `screen_calibration/` (git-ignored, never uploaded).

**Then, on the same replay or match** (read-only), measure the real observation latency for one minute per map:

```
python -m bloonsim.screen live --calib screen_calibration/calib_<map>.json --loadout <loadout> --seconds 60 \
    --latency-log screen_calibration/latency_<map>.jsonl
```

The `reaction_delay_ticks` it prints is what the decision layer's simulated reaction delay should be set to
(`FreshnessLog.reaction_delay_ticks()`; add the decision time and the input latency once those are measured).

**Offline afterwards** (no game needed; done in the repository):

1. Calibrate on `s1_idle` of each map and fix `layout_live.json` with `s1`–`s5` (step 4).
2. Label every 10th frame of `c1`–`c4`: bloon centre, type, camo, regrow. That is 10 frames per clip and 40 per
   map.
3. Score the detector on the labels with `evaluate.score_bloons`, under the same protocols as the synthetic bench
   (visible fraction estimated from the labels).
4. Compare `capture_ms` and the `live` latency log with the synthetic numbers in [README.md](README.md).

## 6c. Send inference clip (read-only)

The bot rebuilds `Observation.own_field_sends` (the opponent's waves on our track) from the bloons entering our
field (README "Send inference"). Synthetic numbers exist; these clips check it on the real client. Record them from
**your own private or offline match against your second account or a friend** (the sender must log what they send),
or from a Battles TV replay whose send log is known (a recorded real match with its trace: `trace/`).

| # | clip name | what the opponent sends (log the round and the moment of each send) | settings |
|---|---|---|---|
| 1 | `x1_spaced` | between rounds 6 and 12: BlueSpaced1, PinkSpaced1, BlackSpaced1, WhiteSpaced1, ZebraSpaced1, one at a time, 5 s apart | `--seconds 60 --hz 10` |
| 2 | `x2_grouped` | the same rounds: RedGroup1, BlueGroup1, GreenGroup1, YellowGroup1, PinkGroup1, then two at once (queued back to back) | `--seconds 60 --hz 10` |
| 3 | `x3_overlap` | during a natural round of the same type (round 4 or 7: Reds / Blues / Greens; round 9: Yellows), a few sets of that type | `--seconds 60 --hz 10` |
| 4 | `x4_heavy` | round 15 or later: RainbowGroup1, CeramicSpaced1, CeramicGroup1, then MOAB, BFB (and a set right behind the blimp) | `--seconds 90 --hz 10` |
| 5 | `x5_boost` | any round: Bloon Boost, then three or four sets within its 12 s | `--seconds 30 --hz 10` |

Use the competitive maps with one entrance first (`the_rift`), then `park` (separate natural and send entrances,
and the natural route leaves through the send entrance). Keep the HUD round number on screen at every round start
(the natural schedule is anchored on it). Then, offline:

1. Run the clip through the estimator (`--calib`, `--loadout`, as in step 6) and log `own_field_sends` per frame.
2. Against the send log: per wave, the right bloon type and set, `first_tick` against the moment the first bloon
   appears at the entrance (frame-accurate in the clip: count frames from the round start), the delay to the frame
   that lists it `new`, and the waves listed that were never sent (natural bloons, children, blimp pieces).
3. Check what the synthetic bench cannot: the real clock (does `round((t - start_t) x 60)` track the game's tick
   over minutes, or does the game slow down when frames drop?), the display delay between a game tick and the
   captured image (a constant offset in `first_tick`), the HUD round number changing on the round's start tick,
   the entry distance per map (where the first bloon is detected) and the real bloon speeds (Bloon Boost 1.2).

## 7. First real input: offline only

This step is the only one that moves the mouse. Do it in the **tutorial** or an **offline** match, keep the game
window in front, and keep a hand on the mouse: moving the mouse to a screen corner doesn't stop it, so press
Ctrl-C in the terminal to stop. Start with one action per run:

```python
# screen_calibration/first_input.py -- run with: .venv/bin/python screen_calibration/first_input.py
import time
from bloonsim.data.gamedata import load_game_data
from bloonsim.data.locate import find_game_data_root
from bloonsim.match.actions import PlaceTower
from bloonsim.screen import backends as B
from bloonsim.screen.actuator import ActionPlanner, Executor
from bloonsim.screen.calibrate import Calibration
from bloonsim.screen.estimator import StateEstimator

gd = load_game_data(find_game_data_root())
cal = Calibration.load("screen_calibration/calib.json")
win = B.find_game_window()
cap = B.QuartzCapture(win["id"])          # or B.ScreencaptureCapture(win["id"])
frame, info = cap.grab()
cal.geometry = cal.geometry.with_window(info)
loadout = ["DartMonkey", "TackTower", "BananaFarm"]
est = StateEstimator(gd, cal, loadout, parallel=False)
t0 = time.monotonic()

def read():
    f, _ = cap.grab()
    return est.update(f, time.monotonic() - t0, full=True)

ex = Executor(B.QuartzBackend(armed=True), ActionPlanner(cal, gd, loadout, est.powers), read=read, estimator=est)
print(ex.execute(PlaceTower("DartMonkey", 60.0, 200.0), read()))   # a legal spot on your map
est.close()
```

Expected: the result has `ok=True` and the tower appears where intended. If verification fails (`verify failed:
...`), the action may still have happened, so look at the screen before retrying. Then try, one at a time:
upgrade (both paths), targeting, sell, a send, a power. In the notes, write down which hotkeys work, how long the
client needs between clicks (`Timing` in `actuator.py`), and whether Escape deselects.

## 7b. First inputs on the memory feed (E1 / E6, E4)

With the recorder running (docs/io/LIVE_MEMORY.md §7, G3 plan §5.1) the bot reads the match from game memory and
verifies every action it clicks against the next frames in memory, not against the screen. The tool is
`bloonsim/live/run.py` (G3 plan §3.9); its building blocks are in `bloonsim/live/actuate.py`. Run every command from
the repository root (`python3 -I tools/venv_run.py . -m bloonsim.live.run ...`).

**Safety.** These rules hold for every command below; the tests pin them (`tests/live/test_actuate.py`,
`tests/live/test_run.py`).

* **A dry run is the default.** Without `--armed` the input backend is `DryRunBackend`: it prints every click and
  key, and nothing reaches the game.
* **Armed input is in-process** (branch `live-aim-act`; owner rule 2026-10-26). `--armed` sends every event through
  the recorder dylib's `/btdb_input` ring (`bloonsim/btv/inproc.py` `InProcBackend`, the game must run with the
  recorder's `input` feature): the dylib calls the game view's own mouse / key handlers, the system cursor does not
  move, no other window can get a click and no Accessibility permission is needed. The planner's screen points are
  turned into window points by subtracting the window origin (`live/run.py` `WindowInput`; a point outside the
  window is refused). `--armed` exits 3 when the segment is absent, inactive, dormant or has no heartbeat. The
  global-event `QuartzBackend` of §7 is not used by `bloonsim/live`.
* **The offline guard** (`OfflineGuard.check`) reads the trace header (`match.live_online`, `match.spectating`,
  `match.local_slot`), the `match` record (`online_flag`, `skip_connection`, `spectating`), the recorder's note and
  every setup record's game mode. `--armed` exits with code 3 and prints the reason, **before any input backend
  exists**, unless the match is offline, not spectated, ours (slot 0 or 1) and a **Training** match (`--allow-mode`
  adds a mode; Sandbox and online modes are refused by default). On the recorded traces: the two Training traces
  are accepted; the three Battles TV traces (spectating), the four Sandbox traces, the two version-1 traces (no
  setup record) and the private Assault match (live online) are refused.
* `--allow-private` is E5 option b only (G3 plan §7 Q2): it also accepts a live online match whose recorder note
  says `live online private match` and whose setups carry `Modes/Private.mode`, and it asks for the typed line
  `private match against my own second account`. It never widens the modes: that match is Assault, so option b also
  needs `--allow-mode Assault`. `Modes/Private.mode` alone is not a refusal: the offline Training practice lobby
  carries it too.
* `--online` (ROADMAP E10; `docs/live/ACCOUNT_SAFETY_2026-11-01.md` §4.7 item 2) also accepts a **live online Arena
  match**, and only when the dylib's mode file `tools/trace/build/btdb_recorder.mode` says `matchmaking` (written by
  the separate matchmaking build of the recorder, §4.7 item 1: not built yet, so today every online match is still
  refused) and you type `I accept the ban risk` at the prompt. Any other online mode, a spectated match or a missing
  file is refused. Read ACCOUNT_SAFETY before using it.
* **Stopping.** Ctrl-C disarms the actuator first (no further input event), then stops. From another terminal,
  `touch game_data/traces/STOP` disarms it at the next input event and ends the run (an armed run refuses to start
  while that file exists: delete it first). More than 4 actions per second on average over 5 s (`--max-rate`) or
  more than 400 actions in a match (`--max-actions`) also disarm it. The run ends at the end of the match, after 30 s
  without a frame (`--idle-s`) or when the match header changes; `--matches N` plays N matches, each guarded again.
* **Calibration check.** Armed, the calibration must name the match's map and our map side (`my_map_side` = the
  side our towers are on, from memory), and the game window must still have the calibrated size: otherwise exit 3
  ("recalibrate"). The window position is re-read at start.
* **No retry.** An action that is not verified within `--verify-timeout` (1 s after its last input) is reported as
  failed and never repeated by the actuator: it may have happened; the next decision sees the truth in memory.

**What "verified" means** (memory-exact; the event is the importer's, from the frames after the action was planned):

| Action | Verified when |
|---|---|
| PlaceTower | `tower_placed` of that tower on our field, within 2 units of the point (the row gets the tower id and cost) |
| UpgradeTower | `tower_upgraded` of that tower to the next tier of that path |
| SellTower | `tower_sold` of that tower |
| SetTargeting | `targeting_changed` of that tower to the mode (already in the mode: nothing to click, verified at once) |
| SendBloons | `send_queued` of that bloonset by us on the opponent's field (the mirror queue holds our sends from purchase); its camo / regrow flags must be the wanted ones, else the row fails with "modifiers ..." and the toggle tracker is corrected |
| ActivatePower | `power_activated` of that power by us |
| UseAbility | the tower's ability timer rises (memory has no ability event) |
| SetAimPoint | the tower's manual aim point (`manual_x/y` in its frame record, trace v3+) within 8 units of the target |
| CollectAt, WithdrawBank | not verified (no effect in memory) |

**Hand aim** (Dartling Gun / Mortar, `bloonsim/live/aim.py`). The loop adds the aim to decisions that issued nothing
while no action is pending. A Dartling's aim is one pointer move (no click) to the point every Dartling shares;
nothing is aimed while a Heli Pilot follows the pointer. A Mortar's aim is: select the Mortar, click its target
button, click the point, deselect. **The target button is not in the layout yet**: add its rect as `aim` to
`layout_live.json` from a screenshot of a selected Mortar's panel and remove `aim` from the layout's
`pending_buttons`; until then the loop does not aim the Mortars (a Mortar `SetAimPoint` would be a plan error,
nothing clicked). Aims do not count towards
`--max-rate` / `--max-actions` (at most one per decision, and only while nothing else is pending).

No check reads cash any more (the E2 cash slack is gone); the selection step's "upgrade panel open" check is a fixed
0.15 s wait (memory cannot see the panel).

**Actuation log** (`--actuation-log`, JSON lines, one row per action; G3 plan §4.4, read by
`python -m bloonsim.live.budgets check --actuation ...`): `seq`, `decision` (the latency row's `seq`),
`decision_id`, `tick`, `early`, `kind`, `action`, `t_submit`, `t_first_input`, `t_last_input`, `t_verified`,
`verify_tick`, `verify_source_t`, `ok`, `reason`, `attempts`, `dry_run`, plus `t_frame_source` (the decision frame's
source time), `frame_to_input_ms`, `frame_to_verified_ms`, `plan_error`, `rejected` and `effect` (what memory saw).
Times are seconds on the loop clock. `rejected` is the engine's reject reason when the game would refuse the action
on the Observation it was planned from (today: an `ActivatePower` whose power has no use left or is still cooling
down, `actuate.power_refusal`, the engine's own checks); nothing is clicked, the row is not a plan error, and an armed
run hands the rejection back to the bot as the engine would, so the reaction policy retries the power as it does in a
headless match.

**Assumptions only your session confirms** (G3 plan §7 Q6). Each is a parameter with this default; tell us which
held:

| Assumption | Default | Change with |
|---|---|---|
| the send menu's camo and regrow toggles are off at match start | off | `--toggles-start off\|on\|unknown` |
| the hotkeys work: `1`-`4` shop, `5`-`7` powers, `,` `.` upgrade paths, Backspace sell, Tab targeting (`screen.actuator.HOTKEYS`) | the layout's `use_hotkeys` | `--hotkeys layout\|on\|off` |
| Escape deselects a tower without opening the pause menu | the layout's `deselect` (`escape` in the planner when the layout says nothing) | `--deselect layout\|escape\|click_empty\|none` |
| the toggles stay as last clicked between sends | the toggle tracker flips on our clicks only | (corrected from our waves' flags) |
| the shop buttons are in the loadout's tower order, the power buttons (`5`-`7`) in the order of the match's power trackers | - | the layout's buttons |
| a click lands within 1 s of verification time in memory | 1 s (+ 0.5 s ring, 2 s file channel delivery) | `--verify-timeout` |

### E1 / E6 session (after the calibration of §2-§4; G3 plan §5.2)

1. Dry run on the live memory feed while you play a Training match by hand (nothing is sent; it prints the clicks it
   would make):
   ```
   python3 -I tools/venv_run.py . -m bloonsim.live.run live --calib screen_calibration/calib.json --dry-run --workers 8 \
       --latency-log screen_calibration/e6_dry_lat.jsonl --decision-log screen_calibration/e6_dry_dec.jsonl.gz \
       --actuation-log screen_calibration/e6_dry_act.jsonl --summary screen_calibration/e6_dry_sum.json
   ```
   Hover a few printed points: they must land on the intended button or field spot. Ctrl-C.
2. Leave and start a new **Training** match; wait before round 1 with the game window in front, a hand on the mouse.
3. The probe (real input through the in-process ring; Training only; about 30 s): a cheap loadout tower on the first legal book spot, a
   targeting change on it, its sale, one action every 2 s, 10 actions:
   ```
   python3 -I tools/venv_run.py . -m bloonsim.live.run probe --calib screen_calibration/calib.json --armed --count 10 \
       --actuation-log screen_calibration/e6_probe_<map>.jsonl --latency-log screen_calibration/e6_probe_lat_<map>.jsonl \
       --summary screen_calibration/e6_probe_sum_<map>.json
   ```
4. Send back `calib.json`, `layout_live.json`, the dry-run and probe logs, the trace name and your notes: which
   hotkeys worked, whether Escape deselects, whether the toggles started off, whether a click was ever off target.

### E4 session: the bot plays an offline match (after E1 / E6; G3 plan §5.3)

The `practice` subcommand (branch `live-practice`, 2026-11-02) replaces the manual "start a Training match by hand"
step: it launches the game itself and needs no hand on the mouse.

1. Steam running, the game NOT running, no `game_data/traces/STOP`; one calibration per map you may get, or one file
   whose map is the practice match's (the practice lobby picks the map: riverside, jungle, ink_blot and mondrian on
   2026-11-02). `--calib` may hold `{map}` / `{side}`, filled from the match (`screen_calibration/calib_{map}.json`).
2. Armed run (stop with Ctrl-C or `touch game_data/traces/STOP`):
   ```
   python3 -I tools/venv_run.py . -m bloonsim.live.run practice --calib 'screen_calibration/calib_{map}.json' --armed \
       --loadout DartMonkey,MortarTower,DartlingGun --workers 8 \
       --latency-log game_data/traces/e4_lat.jsonl --decision-log game_data/traces/e4_dec.jsonl.gz \
       --actuation-log game_data/traces/e4_act.jsonl --summary game_data/traces/e4_sum.json
   ```
   It launches the game with the recorder dylib (`bloonsim/live/practice.py` `PracticeGame.launch`, features
   `trace,ring,screen,input`, no online variable), walks it like `tools/take_lobby_shots.py` (§9): main menu (the
   events panel dismissed) -> Quick Play -> BATTLE SCHOOL -> its practice button -> CONNECTING -> the practice lobby:
   CONFIRM, the loadout's towers picked by name on the tower picker (`practice.PICKER`: page and card point from
   the real shots), READY! -> the match. Then it runs exactly what `live --armed` runs (the guard must accept the
   match: offline Training; the calibration must fit; the in-process input must be live), until the match ends,
   `--max-ticks N` engine ticks or a stop; then it leaves the match (the HUD's Quit? flag -> SURRENDER? YES -> DEFEAT
   -> home; a match that ended by itself: the end screen's home) and quits the game. The navigation clicks go through
   the same in-process ring behind `btv.session.GuardedBackend` (the stop file, pacing, a click cap); the bot's
   actions through `WindowInput` / `InProcBackend` after the guard, as in `live`.
   `--dry-run` instead of `--armed`: the navigation happens (into the match and out), the bot's decisions are logged
   and nothing is clicked in the match. On any unknown screen or timeout the run saves `unknown_<state>_<time>.png`,
   logs it to `<trace dir>/practice_nav/nav.jsonl` (`--nav-dir`), quits the game and exits 4. The summary gets a
   `practice` block: the loadout asked for and the one the trace's setup record holds, how the match was left, how
   the game was quit. It refuses (exit 3) `--online`, `--allow-private`, `--allow-mode`, `--matches`.
3. Do not touch the mouse or the keyboard while it runs; keep the game window on the visible Space (the navigation
   reads the window capture: black frames bring the game to the front, four times, then stop).
4. Send back the trace name, the four files, the summary's `practice` block, `practice_nav/nav.jsonl` with any
   `unknown_*.png`, and anything that looked wrong (a misclick, a stuck panel, a repeated action).

`live` still plays a match started by hand (step 1 of E1 / E6 above, or `--allow-private` for E5).

### E10: one arena match (`live.run arena`, branch `e10-first-match`; only on the owner's go per match)

```
python3 -I tools/venv_run.py . -m bloonsim.live.run arena --armed --online --preset default,behaviour=pro --workers 8 \
    --calib 'screen_calibration/calib_{map}_{side}.json' --max-ticks 60000 --loadout BananaFarm,DartlingGun,GlueGunner \
    --trace-dir game_data/live_sessions/<s>/traces --nav-dir game_data/live_sessions/<s>/nav \
    --shots-dir screen_calibration/lobby --latency-log ... --decision-log ... --actuation-log ... --summary ...
```

Locks before any launch: `--armed --online` only (no `--allow-private` / `--allow-mode` / `--matches`), the once file
(`<nav dir>/arena_once.json`: refuses once a match started and after 3 launches), the dylib mode file `matchmaking`
(`tools/trace/build.py --matchmaking-mode`), the typed line `I accept the ban risk` (asked on stdin; `--accept-ban-risk
LINE` gives it for both locks when the owner said go). The `{side}` in `--calib` makes the run always fall back to
`calib_tablet.json` set to the match's map and side. The walk: Quick Play -> BATTLE ARENAS -> the carousel paged LEFT
to its first view (page dot 1 lit; its left card checked against `nav_arena_7.png`; blind: stop before any room
click) -> the left card, **Yellow Stadium** -> matchmaking (`--queue-s`, 120) -> the lobby (an intro animation first:
the picks wait for the picker panel) -> the loadout, READY! (the lobby's 30 s clock picks a random loadout otherwise)
-> the match: every `*Popup` (the rules popup "FREE POWERUPS") closed before the bot gets input -> the bot -> the
rematch screen's BACK -> quit. Shots: `lobby_loadout.png`, `lobby_wait.png`, `in_match_rules_popup.png`,
`in_match_arena.png`, `end_win.png` / `end_loss.png`.

Status 2026-11-02: **match 1 played** (Yellow Stadium, map patch, lost in round 3 with no tower:
`game_data/live_sessions/e10_match1/reading.md`). Navigation, the guard, the in-process input and the memory feed
worked online; the picks were lost in the lobby intro (random loadout) and the rules popup, never closed, most
likely swallowed every placement. Both fixed on the branch (tests with fakes only); the send panel's measurements
(4 x 2 tiles, chevrons, camo / regen) are in the reading's §0d, not yet in the layout (pending: sends refused at
submit, uncapped).

**Offline check of the chain** (no game; what the coordinator runs before these sessions):
`python3 -I tools/venv_run.py . -m bloonsim.live.run replay <trace> --calib synthetic --fast` plays a recorded trace
through the decision player, the memory planner and `DryRunBackend` and counts the plan errors by kind (exit 1 when
there is one; game rule refusals are counted apart under `rejected`; `--calib synthetic` is the bloonsim UI layout
on the trace's map, or pass a real calibration file).

### Session log and timing report (docs/live/ACCOUNT_SAFETY_2026-11-01.md §4.6, §2.4)

Every `bloonsim.live.run` invocation prints `session <id>` (UTC start time + 6 hex characters,
`20261101T183005Z-3f9a1c`) and writes that id as the `session` field of every latency and actuation row and of the
decision log's `header` and `summary` records. The summary (`--summary`) gets a `session` block: `id`, `cmd`,
`argv`, `start_utc` / `end_utc` (and unix times), `mode_file` (the content of `tools/trace/build/btdb_recorder.mode`,
None when absent), `recorder_log` (the run never writes to `recorder.log`: its path and `size_at_start` /
`size_at_end`, the byte range holding this session's lines), `trace_header` (format, version, game, uuid, pid,
unix_time), `match` (the header's match block), `replay_id` (when the header carries one; the recorder's does not
today), `map`, `mode`, `live_online`, `slot`, `actions`, `by_kind`, `stop` (the end reason) and `logs` (the four
paths). A refused armed run writes the block too. With `--matches N` the summary is `{"session", "matches": [...]}`,
one block per match (the log files are reopened per match: keep one match per invocation when the logs matter).

The report (offline, no game):

```
python3 -I tools/venv_run.py . tools/live_session_report.py game_data/traces/e4_sum.json [--md e4_report.md]
```

takes a summary or a folder (its summaries, else its logs grouped by session id) and prints per session the actions
by kind and p10 / p50 / p90 / n of the reaction delay (rush first spawn to the first spending action, the pros'
definition in `bloonsim/decision/humanreact.py`), the gap between consecutive actions and the click hold time, next to
the pro numbers of `bloonsim/decision/human_reactions.json` (pooled and per threat class when the game data is found;
`--no-classes` skips it) and of `bloonsim/decision/human_timing.json` when that file exists. Every bot quantile below
the pro p10 is flagged **below pro p10**. Hold times are "not logged" until the input backend reports them
(`hold_ms` / `hold_s` on the actuation rows); gaps have no pro numbers until `human_timing.json` lands.

## 8. What to report back

* Whether `CGWindowListCreateImage` works or only `--cli` does.
* The final `layout_live.json`, and the `calibrate` output for 2–3 maps.
* `read` results against the true values on the screenshots: number errors, upgrade panel, powers, send menu.
* `live` timings and flags, the observation latency summary and `reaction_delay_ticks` per map, and the
  `--latency-log` files.
* The recordings of step 6b (they stay in `screen_calibration/`; tell us where they are and what each `--label`
  says), including the `t1_timing` capture rate.
* For step 7: which actions verified, and any that needed different timing or hotkeys.
* For every match the bot played (E4 / E5 / E10): the session folder (`summary.json`, `lat.jsonl`, `dec.jsonl.gz`,
  `act.jsonl`) and its reading, written offline with no game:

  ```
  python3 -I tools/venv_run.py . tools/match_reading.py --session game_data/live_sessions/<name> [--md reading.md]
  ```

  The reading (ROADMAP E10) takes the trace the summary names (or `--trace`; a Battles TV trace alone works too, its
  bot-side sections then say "no session logs") and writes, in plain words: the match header (map, mode, room, sides,
  result, rounds, duration, replay id); a round-by-round table of both players (lives, cash, income, board with tiers,
  the sends each made, the lives lost and the bloons that leaked); the bot's actions by kind (ok / failed / refused /
  plan error, reasons, latency, every action that was not ok); the decision rows around every rush and leak against
  us (threat thinks, fork verdicts and break tick, the fix need and whether it landed before the first lost life,
  holds, licences, rushes without a rush event, sends the layout could not make); the sim's replay of the trace
  (first divergence and lives timeline per slot, and the bot's own fork at the fatal moment through
  `bloonsim.live.predict`); and the class of the fatal moment, the earliest of perception / actuation / verdict /
  strategy with evidence, with the one fix to make first. `--no-sim` skips the replay, `--json` writes the reading as
  data.

## 9. Lobby screenshots (in-match lobby and flag check; `docs/backlog/FEATURE_QUEUE.md` §7)

The lobby state machine (`bloonsim/live/lobby.py`) and the flag-sign reader (`bloonsim/live/flagsign.py`) wait for
these screenshots: the click maps' points and the reading areas come from them. Take them all at one window size
(the maps refuse mixed frame sizes). `tools/take_lobby_shots.py` writes every file below plus `shots.json` (window
points, backing scale, frame px per shot) into `screen_calibration/lobby/`; `--list` shows which mode takes which
shot, `--only` picks some, `--no-launch` uses a game already running with the dylib.

**Autonomous (the default):** `python3 -I tools/venv_run.py . tools/take_lobby_shots.py`. It launches the game
binary with the recorder dylib (features `trace,screen,input`; no online variable), waits for the dylib, the
in-process input, the window and the main menu, and walks by itself: settings -> `settings_version.png`, Weekly Boards
-> `weekly_leaderboard.png`, then a **Training** match. Training is Battle School (the Training traces of 2026-10-17
carry `Modes/Training.mode` + `Modes/Assault.mode` with a scripted local opponent, RUNBOOK "Tutorial / offline
practice"): Quick Play (`CSelectPlayScreen`) -> BATTLE SCHOOL (the lowest of its five buttons, fixed point
(537, 618)) -> the school screen (class expected `CTrainingScreen`; logged, `nav_battle_school.png`) -> its practice
button (art `lobby_screen/practice_icon`, else the word PRACTICE / TRAINING / PRACTICE MODE / TRAINING MODE at 0.92)
-> CONNECTING (`CLiNKMatchmakingScreen`, a second) -> the practice lobby (`CLobbyScreen`, "PRACTICE MODE":
our card, the map picker, QUIT, CONFIRM; `nav_training_0.png`) -> CONFIRM (its checkmark matches the ready art)
-> the same screen's loadout stage (tower picker, three slots + bonus, powers, READY!): Dart Monkey, Mortar
Monkey and Dartling Gun are picked (the picker scrolls three columns per right-chevron click, the last click one
column: page 2 holds the Mortar, page 3 the Dartling; the whole table is `bloonsim/live/practice.py` `PICKER`;
`nav_training_loadout.png`) -> READY! -> the match (`CGameScreen` with the tablet
HUD `CGameHudScreen_Tablet`): `in_match.png`; the Mortar's shop card (the tablet HUD's four cards at y 689) on
our (left) field at the first spot the trace confirms -> selected (`CTowerUpgradeScreen_Tablet`):
`in_match_mortar_target.png`; its Set Target button (default (293, 738), `--mortar-target X,Y` overrides) ->
the aim screen (`CManualTargetScreen`, a reticle over the map): `in_match_mortar_aim_screen.png`; a map click
sets the aim point and closes it; the HUD's "Quit?" flag (531, 749) -> the SURRENDER? dialog
(`CConfirmationScreen`, NO / YES; `nav_quit_popup.png`) -> YES (690, 540) -> the DEFEAT screen
(`CEndGameScreen`, HOME / UPGRADES): `end_training.png` -> HOME; then it quits the game. The way into the match
and out of it is `bloonsim/live/practice.py` (`Navigator`, `PracticeGame`), shared with `live.run practice`
(§7b); the practice traces it records carry `Modes/Training.mode` + `Modes/Defense.mode` + `Modes/Practice.mode` +
`Modes/Private.mode`, offline, and the guard accepts them. Nothing else on the school screen is ever clicked. Runs 3-12 (2026-11-01/02) showed no practice entry on Quick Play's other modes,
on any page of BATTLE ARENAS' room carousel (`CRoomSelectScreen`, rooms only, it wraps around) nor in the
private friends lobby, which only waits for a player who has its code. That private route is the E5 one (second
account): Social Play -> PLAY WITH FRIENDS (`CPlayWithFriendsScreen`) -> CREATE BATTLE -> the mode chooser ->
ASSAULT MODE -> the private room cards (CLASSIC RULES' Enter Battle!, no medallion cost) -> CONNECTING ->
`CLobbyScreen` (our card, the map picker, INVITE, the room code, CONFIRM) -> after CONFIRM the same loadout
stage; the points are in `tools/take_lobby_shots.py`. A matchmaking screen anywhere but the arena's own queue and
that CONNECTING step stops the run at once. Which
screen is up comes from the dylib's screen segment (`bloonsim/btv/memscreen.py`, the top screen's classes) with fixed
waits; buttons are the game's own art (`screenstate.Detector.locate`: settings 0.96, Social Play 0.86, Quick Play 0.91
on the real main-menu shots) or fixed points of the 1089 x 770 window (scaled to yours). Input goes only through the
dylib's ring (stop file `game_data/traces/STOP`, pacing, a click cap). Every screen seen, click (point, name, source:
`fixed` / `discovered` / `click_map` / `option`) and capture is a row of `nav.jsonl`; the in-between screens are saved
as `nav_*.png` (diagnostics).

**Status 2026-11-02 (runs 1-17, the owner's then the coordinator's):** the autonomous route runs end to end and
`screen_calibration/lobby/` holds `settings_version.png`, `weekly_leaderboard.png`, `in_match.png`,
`in_match_mortar_target.png`, `in_match_mortar_aim_screen.png`, `end_training.png` (plus the `nav_*.png`
diagnostics of every screen on the way, and `nav_private_*.png` of the E5 route). Captures go black when the game
window leaves the visible Space (run 15): the tool brings the game back to the front and retries; keep the game
visible while it runs. Still to take: the `--arena` lobby shots (real matchmaking, owner's go) and the guided ones.

**`--arena`** (off by default; real matchmaking): Quick Play -> BATTLE ARENAS (fixed point (540, 364)) -> the room
carousel (`CRoomSelectScreen`, `nav_arena.png`) -> the room at `--arena-room X,Y` (window points on the page the game
opens on). Without `--arena-room` every page is saved (`nav_arena_<n>.png`, paging with the LEFT chevron (63, 401)
until a page matches any earlier one, the carousel wraps, or 8 pages) and the run stops there. Then the
lobby: `lobby_loadout.png`; `lobby_tower_select.png` / `lobby_power_select.png` (slot click, Escape back) only once the
lobby maps hold `slot[0]` / `power_slot[0]`; ready -> `lobby_wait.png`; from there **no input at all**: the match is
lost without towers, `end_loss.png` is taken from the end screen, the game is quit. Nothing is placed or sent.

**`--guided`**: the owner brings up each screen, Enter captures (`r` retake, `s` skip, `q` quit). `end_win.png` and the
three disconnect screens (the E5 private match against the second account) are guided only.

**First run.** It may stop at a screen it does not know (the practice button behind neither menu, a popup, a class
name the tables do not have, the Mortar spot): it then saves `unknown_<state>_<time>.png`, logs the reason and the
screen's classes in `nav.jsonl` and quits the game. That shot and the log are the input for the fix (a class pattern,
a fixed point); send both back. The terminal prints every screen change and, every 4 s, what a wait is waiting for and
the screen on top; no wait lasts more than its timeout (30 s for the main menu, 25 s per menu step).

Real classes seen so far (first run 2026-11-01): `CDGSplashScreen` (launch splash, waited through),
`CMainMenuScreen` with the children `CTitleOverlayScreen` and `CPlayerStatsOverlayScreen`, and `CEventsPanelPopup`,
the news / events panel the client opens over the menu about 4 s after it appears (memscreen state `NEWS`): it is
dismissed with its BACK button (art, else the news panel's fixed point) before every menu step, as are popups (their
close / no / ok).

| file | screen | what must be visible |
|---|---|---|
| `lobby_loadout.png` | arena lobby, opponent just found, nothing clicked | the offered map and its name, the map-skip button, the three tower slots, the power slots, the ready button, the countdown |
| `lobby_tower_select.png` (+ `_2`, ... per page) | what a click on a tower slot opens | every selectable tower icon |
| `lobby_power_select.png` | what a click on a power slot opens | Tower Boost, Bloon Boost, Red Hot Spikes |
| `lobby_wait.png` | lobby after ready | the waiting / countdown state with ready pressed |
| `in_match.png` | our own arena match | the HUD (cash, lives, round), no panel open |
| `opponent_disconnected.png` | in a match (E5: drop the second account's network) | the "Your opponent has disconnected, waiting for their response" dialog |
| `reconnecting.png` | in a match (E5: our network off a few seconds) | what the client shows while reconnecting |
| `disconnect.png` | in a match (E5: our network off until it ends) | the connection-lost dialog and its OK button |
| `end_win.png` | end of a won match | the victory screen, before any click |
| `end_loss.png` | end of a lost match | the defeat screen, before any click |
| `weekly_leaderboard.png` | Weekly Competition leaderboard (flag check) | the board as this account sees it (rows, or "No data found") |
| `settings_version.png` | settings screen (flag check) | the version string |
| `in_match_mortar_target.png` | a match with a Mortar placed and selected, its panel open | the target button that opens the aim screen (the aim actuator's `aim` placeholder) |
| `in_match_mortar_aim_screen.png` | the Mortar's aim screen, before any click | the reticle over the map |
| `end_training.png` | right after leaving a Training match through the pause menu's home | whatever the client shows then |

Then `python3 -I tools/venv_run.py . -m bloonsim.live.lobby --init-maps` writes the placeholder maps
(`screen_calibration/lobby/<state>.json`, each naming its screenshot), the rectangles are filled from the shots,
and `--status` lists what is still missing. The owner alone sets `"approved": true` and `"approved_by"` in each map;
until then an armed lobby is refused.
