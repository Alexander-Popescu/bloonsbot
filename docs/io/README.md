# Screen I/O layer (`bloonsim/screen/`)

The live bot reads the game state from the client's memory (`bloonsim/live/`, [LIVE_MEMORY.md](LIVE_MEMORY.md)): the
memory feed builds the decision layer's Observation. What remains of the screen layer is the geometry that turns an
action into window points:

* **Calibration:** where the two fields and the HUD anchors are in the game window, saved as a JSON file that
  `live.run --calib` loads.
* **Layouts:** the HUD's buttons, text boxes and anchors in canonical px (`sim_ui`, `tablet`, `live_guess`).
* **Actuation:** an action from `bloonsim.match.actions` becomes steps (move, click, key, wait, verify) at those
  points, executed on its own thread and verified against later Observations.

Input reaches the game only through the in-process ring (`btv.inproc.InProcBackend`, wrapped by
`live.run.WindowInput`); `backends.QuartzBackend` (`CGEventPost`) is not used by the live bot and refuses every
event unless armed. [LIVE_CALIBRATION.md](LIVE_CALIBRATION.md) is the runbook of the live steps.

**Archived:** the screen-*reading* path (frames -> Observation: `estimator`, `readers/{field,towers,hud,pursuit}`,
`sends`, `workers`, the synthetic frames `synth`, `bench`, `evaluate`, `annotate` and the CLI's perception commands)
is in [`archive/screen_perception/`](../../archive/screen_perception/), with its tests and this file's former
sections on the estimator, bloon perception, send inference and the benchmarks (git history of this file at
bbeff39a). [`archive/README.md`](../../archive/README.md) says what would revive it.

## Modules

| module | role |
|---|---|
| `geometry.py` | Coordinate frames (below). `WindowInfo` (window rect in points and its backing scale) and `FrameGeometry` (frame -> canonical -> side-local), both JSON-serialisable. `sim_ui_geometry` is the bloonsim UI canvas's. |
| `calibrate.py` | `calibrate(frame, map, layout, ...)`: finds the two fields by multi-scale matching of the map's side art (`calibrate_fields`), then the HUD anchors of a layout (`find_anchors`). Produces a `Calibration` (geometry, layout, map, my side, scores, anchor positions) with `save` / `load` as JSON. `to_canon` resamples a frame to canonical px. |
| `layout.py` | HUD layouts (`HudLayout`: text boxes, buttons, upgrade pips, power faces, anchors, client options; `save` / `load` as JSON). `BUILTIN`: `sim_ui` (exact for the bloonsim UI), `tablet` (the real client's tablet HUD, measured on 2026-11-02 screenshots), `live_guess` (provisional). `get_layout(name or path)`. `ResolvedLayout.button_centre(key)` gives a key's canonical point given the calibration's anchors. `send_page_table` / `SEND_TOP` / `SEND_BOTTOM`: the arena send panel's pages. `is_pending`: keys the planner refuses until measured. |
| `actuator.py` | `ActionPlanner` turns an action into `Step`s. `AsyncExecutor` (live) queues actions and runs them on its own thread with human-shaped pacing (`InputPacer`, `HumanGaps`, `decision/human_timing.json`), verified by later Observations. `Executor` is the synchronous, turn-based variant. `DryRunBackend` only logs. |
| `live.py` | Loop plumbing: `StampedObservation`, `FreshnessLog` (observation latency, the `reaction_delay_ticks` hook), `ThreadedCapture`, `ObservationPipeline`, `LiveLoop`. The memory feed (`live.feed.MemoryFeed`) produces `StampedObservation`s and uses `FreshnessLog`. |
| `backends.py` | macOS through ctypes: window list (`find_game_window`, `pick_window`: matched by owner or pid, never by title), `CGWindowListCreateImage` capture (with the `screencapture` CLI as fallback), `KEYCODES`, permission checks, `QuartzBackend` (refuses unless `armed=True`). |
| `art.py` | Access to `assets_local/`: map side art and props layers, tower and bloon sprites, BMFont glyphs. |
| `imaging.py`, `templates.py` | PNG load / save, crop / resize / gray; masked normalised cross-correlation through FFT, local refinement, peaks with non-maximum suppression (calibration, `btv.screenstate`). |
| `readers/text.py` | OCR with the game's own BMFont glyphs (`oetztype_*`), `parse_int` / `parse_signed`; used by the lobby picker (`btv.picker`) and `btv.screenstate`. |
| `__main__.py` | CLI: `calibrate` (offline: frame -> calibration JSON), `doctor`, `capture` (these touch the system and are never run by tests). |
| `tools/record_frames.py` | Read-only timestamped recording of the game window to disk. |

## Coordinate frames

```
screen points --(WindowInfo: origin, backing_scale)--> frame px --(x k)--> canonical px --(- field origin, / 2)--> side units
```

* **Screen points:** window coordinates in points. Frame px = (point - window origin) x backing scale (2 on Retina
  screens).
* **Canonical px:** 2 px per game unit, the resolution of the extracted art and of the bloonsim UI canvas.
  `canon = frame x k`.
* **Side units:** the simulator's field coordinates, 240 x 320 per side. Each field's canonical origin is measured
  by calibration, and `side = (canon - field_origin) / 2`.
* **Other frames** (helpers in `geometry.py`): the game's logical 480 x 320 (left side x < 240) and the replay wire
  format (field centre = (120, 160)).

Every HUD position comes from the layout, given relative to the screen-left field's origin or to an anchor sprite.

## Calibration JSON

A calibration file is `Calibration.to_json()`: `geometry` (`FrameGeometry`: `k`, both field origins, frame size,
`window` = `WindowInfo` with its backing scale), `layout` (the whole `HudLayout`), `map_name`, `my_map_side`,
`field_scores`, `anchor_pos`, `anchor_scores`. It is built from one in-match frame:

```
python -m bloonsim.screen calibrate --frame screen_calibration/lobby/in_match.png --map mondrian --layout tablet \
    --side left --backing-scale 2 --out screen_calibration/calib_tablet.json
```

`python -m bloonsim.screen` keeps `calibrate`, `doctor` (permissions, the game window) and `capture` (one screenshot
of the game window); its `annotate`, `read`, `dryrun`, `live` and `bench` commands and `calibrate --overlay` needed
the archived perception modules and are archived with them.

`live.run --calib` loads it (`load_calibration`; `synthetic` = `sim_ui_geometry` + `sim_ui_layout`). `{map}` /
`{side}` in the spec are filled from the match; a missing per-map file falls back to `calib_tablet.json` beside it,
retargeted to the match's map and side (`retarget_calibration`). `check_calibration` refuses a map or side mismatch,
and the window must still have the calibrated size (its origin is followed). Tests:
`tests/screen/test_screen_tablet.py` (the reference geometry from the layout constants, and the real screenshots
when present: field match, anchors, JSON round trip, shop / Set Target / send-panel points).

## Layouts

A `HudLayout` holds, in canonical px: `anchors` (sprites `find_anchors` locates), text boxes, buttons (`shop:<i>`,
`up:0` / `up:1`, `sell`, `target`, `aim`, `power:<i>`, `send_panel`, `send:<BloonSet>`, `send_page_left` /
`send_page_right`, `toggle:camo` / `toggle:regrow`, ...) and `options` (`place_mode`, `use_hotkeys`, `deselect`,
`mirror_missing_field`, `pending_buttons`). Keys in `pending_buttons` are refused by the planner (`PlanError`) until
measured. A layout is saved and loaded as JSON (`get_layout` takes a built-in name or a path). The arena send panel
pages through `send_page_table()` (data order, the binary's paging: 4 visible, step 4).

## Actuation

`ActionPlanner` (and `live.actuate.MemoryActionPlanner`, the live one) turns an action into steps. Placement is a
click on the shop button, then a click on the field point (`place_mode`). Upgrade, sell and targeting first select
the tower, then press the panel buttons or the hotkeys (`HOTKEYS`) when `use_hotkeys` is set. Sends open the send
panel, page to the cell and set the camo / regrow toggles. Powers with a target point get a second click. Each plan
ends with a verify step on a later Observation (cash, tiers, targeting, cooldown, send queued).

`AsyncExecutor(backend, planner)` never blocks the loop:

* **`submit(action)`** puts an `ActionTicket` on a queue and returns at once.
* **The worker thread** paces the inputs (`InputPacer`, human gaps), plans from the newest published Observation and
  sends the input steps.
* **Verification** uses Observations the loop publishes through **`observe(stamped)`**; one only counts if it was
  captured after the action's last input. On a failure the worker deselects and retries once.
* **`observe`** returns the tickets finished since the last call; each records submit / start / input / effect /
  verified times (`latency_summary()`).

## Observation freshness and the reaction-delay hook

`FreshnessLog` keeps a rolling window of `StampedObservation` latencies (mean, p50, p90, p95, max), can append one
JSON line per frame, and gives `reaction_delay_ticks()`: ceil((latency at `quantile` (0.9) + `decide_s` +
`actuate_s`) x 60). `slot_kwargs()` returns `{"reaction_delay_ticks": n}` for `match.runner.PlayerSlot`;
`subscribe(fn)` calls `fn(n)` whenever the value changes. `live.py` imports nothing from the decision code.
