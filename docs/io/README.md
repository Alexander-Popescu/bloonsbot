# Screen I/O layer (`bloonsim/screen/`)

This layer lets the bot play the real Bloons TD Battles 1 client (Steam, macOS, v6.24) through its normal window:

* **Reading:** a window frame becomes a `bloonsim.match.observation.Observation`, plus estimates of things the
  screen doesn't show.
* **Acting:** an action from `bloonsim.match.actions` becomes clicks and keys at the right screen points. Each
  action is checked by reading the screen again afterwards.

Everything has been built and tested **offline**, on synthetic frames drawn by the bloonsim UI with the real game
art. Nothing has been run against the real client yet. [LIVE_CALIBRATION.md](LIVE_CALIBRATION.md) is the runbook
for the first live steps.

## Modules

| module | role |
|---|---|
| `geometry.py` | Coordinate frames (below). `WindowInfo` (window rect in points and its backing scale) and `FrameGeometry` (frame → canonical → side-local), both JSON-serialisable. |
| `art.py` | Access to `assets_local/`: map side art and props layers, tower and bloon sprites, BMFont glyphs. |
| `templates.py` | Masked normalised cross-correlation through FFT (float32 option, cached template spectra), local refinement, peaks with non-maximum suppression, multi-scale search. |
| `calibrate.py` | Finds the two fields by multi-scale matching of the map's side art, then the HUD anchors of a layout. Produces a `Calibration` (geometry, layout, map, my side), saved as JSON. |
| `layout.py` | HUD layouts: text boxes, buttons, upgrade pips, power faces, anchors, client options. `sim_ui` is exact for the bloonsim UI. `live_guess` is a **provisional** guess for the real client. |
| `readers/text.py` | OCR with the game's own BMFont glyphs (`oetztype_*`): masked NCC per glyph, greedy left-to-right placement, baseline check. |
| `readers/hud.py` | Cash, lives, income and round. Upgrade panel (open/closed, tier pips, sell value, targeting word), power buttons (cooldown overlay, greyed), send cells (live, unaffordable, locked), camo/regrow toggles. |
| `readers/field.py` | Bloons on both fields. Takes the residual against the known map art inside a corridor around the routes, then classifies by colour likelihood, matches per-type templates at 1 px/unit and refines on the canonical image. Groups that can't be resolved fall back to estimates from blob area. Each detection gets its distance along the route from a nearest-route-point lookup. |
| `readers/towers.py` | Tower identification. Ring colour signatures (independent of rotation) narrow the candidates, then masked NCC over rotations picks the match. Gives type plus the set of upgrade combinations that share the sprite. |
| `estimator.py` | `StateEstimator` fuses the readers with the simulator (details below). |
| `workers.py` | Runs field detection in two worker processes. The readers are bound by the GIL, so threads give little speedup. |
| `actuator.py` | `ActionPlanner` turns an action into steps (move, click, key, wait, verify). `Executor` runs the steps on an input backend, verifies with fresh reads, retries once and books the action into the estimator. `DryRunBackend` only logs. |
| `backends.py` | macOS through ctypes only: window list, `CGWindowListCreateImage` capture (with the `screencapture` CLI as fallback), `CGEventPost` mouse and keyboard, permission checks. `QuartzBackend` refuses to post any event unless `armed=True`. |
| `synth.py`, `simgame.py` | The offline test bed. `SimUiRenderer` draws observations with the real art. `Degrade` and `embed` scale, offset, blur, add noise and JPEG artefacts. `SimGameWindow` is a real `Match` drawn as degraded frames that accepts screen-point clicks and keys through the bloonsim UI's own input code. |
| `bench.py`, `evaluate.py`, `annotate.py` | The synthetic benchmark, detection scoring (Hungarian matching) and the overlay image used to check a calibration. |
| `__main__.py` | CLI: `calibrate`, `annotate`, `read`, `dryrun`, `bench` (offline); `doctor`, `capture`, `live` (these touch the system and are never run by tests). |

## Coordinate frames

```
screen points --(WindowInfo: origin, backing_scale)--> frame px --(x k)--> canonical px --(- field origin, / 2)--> side units
```

* **Screen points:** the coordinates CoreGraphics events use. Frame px = (point − window origin) × backing scale
  (2 on Retina screens).
* **Canonical px:** 2 px per game unit, which is the resolution of the extracted art and of the bloonsim UI
  canvas. `canon = frame × k`. All readers work at this resolution.
* **Side units:** the simulator's field coordinates, 240 × 320 per side. Each field's canonical origin is measured
  by calibration, and `side = (canon − field_origin) / 2`.
* **Other frames** (helpers in `geometry.py`): the game's logical 480 × 320 (left side x < 240) and the replay wire
  format (field centre = (120, 160)).

The actual layout of the real client's HUD is **unknown** (assets.md §4.4/§6.8). Only the field geometry is
measured robustly: on synthetic frames the origin error is ≤ 0.45 units at any scale. Every HUD position comes
from the layout, given relative to the screen-left field's origin or to an anchor sprite.

## Estimator

`StateEstimator.update(frame, t)` returns an `Estimate`: an `Observation` plus `opponent_cash_bounds`,
`opponent_income_bounds`, confidences, flags, the raw HUD read, detections and per-stage timings.

* **Numbers:** a `NumberFilter` per value. Predictions come from our own booked actions and payouts. Readings are
  gated by OCR score. Lives can only go down and round only up. Big jumps must be seen twice in a row before they
  are accepted.
* **Bloons:** a `BloonTracker` per side. Detections are matched to tracks (Hungarian) on predicted route distance,
  using speeds from `engine.bloons.bloon_speed`. Stable ids are kept, and tracks coast through occlusion.
* **Own towers, sends and powers:** booked through `note_action`, which the executor calls after a verified
  action. Prices come from GameData. The send menu (costs, unlocks, modifier prices) comes from `match.sends.quote`
  on a shadow `MatchState`.
* **Opponent towers:** a tower must appear over several frames before it counts. It is then identified
  asynchronously (at most 2 identifications per frame), with a majority vote over the opponent's loadout once it is
  known. Each new opponent tower is booked as a purchase.
* **Opponent economy:** nothing of it is displayed. `OpponentEconomy` keeps interval bounds: start cash plus
  payouts, minus the purchases we saw, plus the eco from sends we infer.
* **Parallelism:** `parallel="process"` runs the two field detectors in worker processes, threads run tower
  identification, and the HUD is read in the main thread.

## Actuator

Placement is a click on the shop button, then a click on the field point (the `place_mode` option also allows
drag). Upgrade, sell and targeting first select the tower with a click, then press the panel buttons or the
hotkeys (`,` `.` Backspace Tab; shop 1–4, powers 5–7) when the layout option `use_hotkeys` is set. Sends optionally
open the send panel and set the camo/regrow toggles. Powers with a target point get a second click.

Each plan ends with a verify step that re-reads the screen:

| action | check |
|---|---|
| place, send | cash dropped, allowing one income payout of slack |
| upgrade | the pips show the new tiers |
| targeting | the targeting word changed |
| power | the cooldown overlay appeared |

`SetAimPoint` and `TowerCommand` aren't supported (`PlanError`).

## Measured on synthetic frames

All numbers come from the bloonsim UI drawing with the real art on map `park`, Apple-silicon Mac.

| what | result |
|---|---|
| Calibration (1.3× scale, noise σ = 4) | field origin error 0.40 units, scale within 1 %, 2.9 s |
| HUD numbers (scale 0.8–1.37, JPEG q = 85) | cash, lives, income, round exact in tests. Benchmark over 30 frames: cash 100 %, lives and round 96.7 % (a missed read on the first frame only, then filtered) |
| OCR latency | about 7 ms for the four numbers, about 14 ms for the full HUD with widgets |
| Bloons, benchmark (busy match: 5 towers per side with upgrades, 10 send types incl. MOAB, camo/regrow) | recall 0.71, precision 0.89, type 0.88, variant 0.80, position error 1.1 units |
| Bloons, test scene (17 spaced bloons, Red to Ceramic, some camo) | recall 0.88, precision 0.83, type 0.87, position error 0.8 units |
| Opponent towers | single-frame type accuracy 73–87 % when restricted to the loadout. Benchmark tracker: 3 of 4 identified |
| Latency per frame (process mode) | mean 71 ms, p95 103 ms, so 10 Hz holds. Stages: canonical resample 11, HUD 25, bloons 55 (parallel), towers 4 ms |
| Closed loop (`SimGameWindow`) | place, 2× upgrade, targeting, send, power and sell all executed and verified |

To reproduce: `python -m bloonsim.screen bench --frames 30`. The test files are `tests/screen/test_screen_*.py`;
the benchmark test is marked `slow`.

### Known weaknesses

* **Overlapping groups:** dense or overlapping groups (e.g. `ZebraGroup1`) give too few or too many instances.
  The area fallback guesses the count.
* **Selected tower's range disc:** while a tower is selected, the translucent range disc floods the residual on
  that field, giving many false bloons in the bloonsim UI. The real client draws a range circle too. A fix would
  mask the disc of the selected tower, which the actuator knows.
* **Tower confusions:** Glue Gunner vs Dartling or Ninja at some angles. Mortar sprites split into separate blobs
  (handled by pairing nearby blobs). Upgrade tiers are only known as the set of combinations that share a sprite.
* **Power uses:** "xN" use counts on power buttons aren't read reliably. The bot's own bookkeeping is used instead,
  and the flag `power_uses_mismatch` is raised when the two disagree.

## Needs live calibration (open questions)

1. **HUD arrangement of the real client** (positions, anchors, fonts, sizes). The `live_guess` layout is a guess
   and must be corrected in `screen_calibration/layout_live.json`. The send menu and its states, the upgrade
   panel's pips, the closed-panel probe, the power cooldown look and the toggles all need real screenshots.
2. **Which field is ours.** The default is the screen-left field. Calibration flags it, and `--side` overrides it.
3. **Does `CGWindowListCreateImage` still work** on the user's macOS (deprecated in 14/15)? The fallback is
   `capture --cli` (the `screencapture` tool, which writes a file per frame and is much slower).
4. **Client input behaviour:** does Escape deselect or open the pause menu (the live layout uses `deselect: none`)?
   Are drag-to-place and the hotkeys as listed in `research/strategy/mechanics_tips.md`? How long between clicks
   does the client need?
5. **Window scale:** fonts and art at the client's render scale. OCR template sizes come from calibration, and an
   unusual window size may need `--layout` sizes adjusted.
