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
python -m bloonsim.screen calibrate --frame screen_calibration/shot1.png --map park --layout live_guess \
    --out screen_calibration/calib.json --overlay screen_calibration/overlay1.png
```

Check the printed JSON:

* `field_scores`: both should be above about 0.6. Low scores mean the wrong map, a covered field, or a client that
  draws the map differently from the extracted art.
* `px_per_unit`: should be the same for both fields (calibration refuses if they differ by more than 2 %).

Then check `overlay1.png`. The two field rectangles (yellow) must sit exactly on the playfields, and the route
lines (cyan) must follow the track. Anchors are green when found and red when not; text boxes are orange and
buttons blue. An offset of even 2–3 px here means misplaced clicks later.

**Which side is ours.** By default the bot's side is the **screen-left** field. If the client shows our field on
the right, pass `--side right` (the map side we play, not the screen position). `my_map_side` in the output must be
the side our towers are on.

## 4. HUD layout

The HUD arrangement of the real client is **unknown**, so `live_guess` is only a starting point. Anchors (cash and
lives icons, round, bloon, tower and powers buttons) are searched over the whole frame. In the calibrate output,
`anchors_found` and `anchor_scores` show which were found.

1. Write the guess out as an editable file:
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

## 8. What to report back

* Whether `CGWindowListCreateImage` works or only `--cli` does.
* The final `layout_live.json`, and the `calibrate` output for 2–3 maps.
* `read` results against the true values on the screenshots: number errors, upgrade panel, powers, send menu.
* `live` timings and flags, the observation latency summary and `reaction_delay_ticks` per map, and the
  `--latency-log` files.
* The recordings of step 6b (they stay in `screen_calibration/`; tell us where they are and what each `--label`
  says), including the `t1_timing` capture rate.
* For step 7: which actions verified, and any that needed different timing or hotkeys.
