# Screen I/O layer (`bloonsim/screen/`)

This layer lets the bot play the real Bloons TD Battles 1 client (Steam, macOS, v6.24) through its normal window:

* **Reading:** a window frame becomes a `bloonsim.match.observation.Observation`, plus estimates of things the
  screen doesn't show.
* **Acting:** an action from `bloonsim.match.actions` becomes clicks and keys at the right screen points. Each
  action is checked by reading the screen again afterwards.

Everything has been built and tested **offline**, on synthetic frames drawn by the bloonsim UI with the real game
art. Nothing has been run against the real client yet. [LIVE_CALIBRATION.md](LIVE_CALIBRATION.md) is the runbook
for the first live steps.

**Role since 2026-10-19 (user decision):** the live bot reads the game state from the client's memory
(`bloonsim/live/`, [LIVE_MEMORY.md](LIVE_MEMORY.md)): the memory feed builds the decision layer's Observation. Screen
*reading* is a cross-check of that feed only, never a second decision path; the actuator (clicks, verification
against the next Observations) is still this layer's. `bloonsim.live.feed.MemoryFeed` offers the same loop interface
as `ObservationPipeline` (`step()`, `FreshnessLog`, `slot_kwargs()`), so `LiveLoop` runs on either.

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
| `readers/field.py` | Bloons on both fields: the side models (background, its 3×3 envelope, route lookup, occluders), the colour model, and `FieldReader.detect_bloons`, which runs the pursuit detector (`method="pursuit"`, default) or the older blob + NCC detector (`method="ncc"`). Each detection gets its distance along the route from a nearest-route-point lookup. |
| `readers/pursuit.py` | The pursuit detector (section "Bloon perception" below): route-constrained template pursuit with a shared explanation of the foreground. |
| `readers/towers.py` | Tower identification. Ring colour signatures (independent of rotation) narrow the candidates, then masked NCC over rotations picks the match. Gives type plus the set of upgrade combinations that share the sprite. |
| `estimator.py` | `StateEstimator` fuses the readers with the simulator (details below). |
| `sends.py` | `SendInference`: the opponent's waves entering our track, from the tracked bloons, as `Observation.own_field_sends` in the engine layout (section "Send inference"). |
| `sendbench.py` | The send-inference validation: a headless match with known sends drawn as frames, read by the estimator, compared with the engine's own field (`python -m bloonsim.screen.sendbench`). |
| `workers.py` | Runs field detection in two worker processes. The readers are bound by the GIL, so threads give little speedup. |
| `actuator.py` | `ActionPlanner` turns an action into steps (move, click, key, wait, verify). `AsyncExecutor` (live) queues actions and runs them on its own thread, verified by the frames the loop publishes; it never blocks the estimator. `Executor` (offline, turn-based) runs the steps synchronously, verifies with fresh reads, retries once and books the action into the estimator. `DryRunBackend` only logs. |
| `live.py` | The live loop: `ThreadedCapture`, `ObservationPipeline` (timestamped `StampedObservation`s), `FreshnessLog` (observation latency, the `reaction_delay_ticks` hook), `LiveLoop` (10 Hz, books finished actions on the loop thread). |
| `backends.py` | macOS through ctypes only: window list, `CGWindowListCreateImage` capture (with the `screencapture` CLI as fallback), `CGEventPost` mouse and keyboard, permission checks. `QuartzBackend` refuses to post any event unless `armed=True`. |
| `synth.py`, `simgame.py` | The offline test bed. `SimUiRenderer` draws observations with the real art. `Degrade` and `embed` scale, offset, blur, add noise and JPEG artefacts. `SimGameWindow` is a real `Match` drawn as degraded frames that accepts screen-point clicks and keys through the bloonsim UI's own input code. `RealtimeSimGame` runs it on the wall clock with thread-safe capture and input, for the asynchronous loop. |
| `bench.py`, `evaluate.py`, `annotate.py` | The synthetic benchmark, detection scoring (Hungarian matching) and the overlay image used to check a calibration. |
| `__main__.py` | CLI: `calibrate`, `annotate`, `read`, `dryrun`, `bench` (offline); `doctor`, `capture`, `live` (these touch the system and are never run by tests; `live` only reads). |
| `tools/record_frames.py` | Read-only timestamped recording of the game window to disk, for the calibration plan. |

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
  payouts, minus the purchases we saw, plus the eco from sends we infer. Each wave the send inference emits calls
  `spend` with its plain menu price (a lower bound: camo / regrow cost more) and `eco` with its income change
  (`StateEstimator._book_send`); before that branch `eco()` was never called.
* **Opponent sends on our track:** `Observation.own_field_sends`, filled by `screen.sends.SendInference` from the
  own side's tracks every frame (section "Send inference"); `send_inference=False` leaves it empty.
* **Parallelism:** `parallel="process"` runs the two field detectors in worker processes, threads run tower
  identification, and the HUD is read in the main thread. `timings_ms["detect_cpu"]` is the CPU time of the
  slower side's detection.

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

The cash checks are lenient: the slack is a whole income payout, so a check can pass when the action didn't land.
For example, the game refuses a send when 5 sends are already queued against the opponent (`SEND_QUEUE_SIZE`). A
stricter check would compare the read cash with the estimator's own prediction, or read the send queue.

### Asynchronous execution (live)

`AsyncExecutor(backend, planner)` never blocks the estimator loop:

* **`submit(action)`** puts an `ActionTicket` on a queue and returns at once.
* **The worker thread** waits `between_actions` after the previous action. It plans from the newest published
  estimate, sends the input steps and sleeps in real time.
* **Verification** uses frames the loop publishes through **`observe(stamped)`**. A frame only counts if its
  capture started after the action's last input. The timeout applies to the capture time, and the frame's
  Observation may arrive up to `publish_slack` (1 s) later, so perception latency doesn't fail a check. On a
  failure the worker deselects and retries once.
* **`observe`** swaps one reference and returns the tickets finished since the last call. `LiveLoop` books the
  successful ones into the estimator (`note_action`) on the loop thread. The executor itself never captures,
  reads or touches the estimator.
* **Each ticket** records `t_submit`, `t_start`, `t_input` (last input before the passing check),
  `t_effect_capture` (capture start of the first frame that passed) and `t_verified` (when that frame's
  Observation was ready). From these it gives **click-to-screen** (`t_effect_capture − t_input`) and
  **click-to-verified**. `latency_summary()` aggregates them.

## Observation freshness and the reaction-delay hook

`ObservationPipeline.step()` (`live.py`) returns a `StampedObservation`: the Estimate plus monotonic timestamps.

| stage | from → to |
|---|---|
| capture | capture start → frame in memory (`ThreadedCapture` grabs on its own thread, so capture overlaps perception) |
| wait | frame in memory → the loop takes it |
| perceive | the estimator's wall stages: canonical resample, detection beside the HUD read, towers |
| build | the rest of `update`: tracking, economy, building the Observation |
| total | capture start → Observation ready: how old the newest information is when the decision layer gets it |

* **`FreshnessLog`** keeps a rolling window of these (mean, p50, p90, p95, max). It can append one JSON line per
  frame (`--latency-log` on the `live` command) and logs a summary line every `every` frames.
* **The hook** is `FreshnessLog.reaction_delay_ticks()`: ⌈(latency at `quantile` (0.9) + `decide_s` +
  `actuate_s`) × 60⌉.
  * `slot_kwargs()` returns `{"reaction_delay_ticks": n}`, which fits `match.runner.PlayerSlot` (and
    `dataclasses.replace` on one). `match.pool` and `players.bot_adapter` take the same number as
    `opponent_reaction_delay_ticks`.
  * `subscribe(fn)` calls `fn(n)` whenever the value changes.
  * `live.py` imports nothing from the decision code.
* **The game time** given to the estimator is the frame's capture time on the game clock, not the time it was
  processed.

## Bloon perception (pursuit detector)

Bloons in BTD Battles sit on the route polylines: the simulator puts them at most 0.125 units off. They are drawn
in list order, with MOAB-class above, and only props layers ≥ 4 and HUD overlays hide them. The pursuit detector
(`readers/pursuit.py`) uses this route prior and explains the foreground greedily, best fit first.

1. **Foreground.** Pixels whose residual falls outside the background's 3×3 min/max envelope (threshold 40;
   24 for colour gating, which keeps a White bloon on the white path), inside the route band, outside tower
   bodies.
2. **Plausible families.** A family is a type plus camo, e.g. `Red:plain`, with a colour histogram and a
   15th-percentile likelihood threshold. A family counts as plausible when enough foreground pixels are likely
   under its colours. MOAB-class families must cover 15 % of their area inside one blob, so half-visible blimps
   at the field edge still count.
3. **MOAB-class first.** Per blob, templates are rotated to the route heading there (±10°, cached in 10° steps)
   and correlated over the blob's region by FFT. The best placement is refined over the damage stages with
   clipping. A MOAB hides what it covers, so its whole silhouette is marked explained.
4. **Small bloons, up to 4 rounds.**
   1. *Coarse search.* At 0.5 px per unit, one GEMM gives every family template's SSD gain on the coarse route
      cells near unexplained foreground. The patch channels are [u·f, u, u·G] and the template vectors
      [2s, −|s|², −mask].
   2. *Candidates.* Local maxima become peaks, and each peak gets its top 3 families by colour log-likelihood
      (this stops large in-between templates such as Ceramic from winning over Green).
   3. *Along-route placement.* A batched pixel check of each candidate along the route: coarse shifts of 2 units
      over ±4, then ±1, with subpixel steps of 1/3. Each placement is scored on good pixels, pixels where the
      background shows instead, a robust log-likelihood ratio, and fresh (unexplained) pixels.
   4. *Variant choice.* Within one silhouette (camo or not, damage stage) the likelihood ratio decides. Between
      silhouettes (regrow heart or not) the score is good − 2 × background pixels, which a larger silhouette can't
      inflate with neighbours of the same colour.
   5. *Greedy acceptance.* Best fit first (the share of a candidate's visible discriminative pixels that match),
      so a bloon drawn on top is explained before the ones under it. A candidate whose pixels were taken earlier
      in the round is placed again along the route. Accepted pixels keep 40 % of their weight (`share`), so
      overlapping bloons can reuse them. Same-type duplicates within 4.5 units are dropped.
5. **Next rounds** only look at what is still unexplained.

The cost is about 1 ms of GEMM, plus batched pixel checks, which dominate. CPU per side is 70–120 ms in dense
frames (100–160 bloons per side; measured at load 60–120), and a few ms in quiet ones. The two sides run in
parallel processes.

### Benchmark

The bench (`bench.py`, `python -m bloonsim.screen bench`) was made harder:

* **Scenario.** Round forced to 24, so every send is unlocked. Both players send every step, rotating through
  grouped (heavily overlapping) and spaced sends, camo / regrow / camo+regrow, Ceramic damage bands, and MOAB,
  BFB and ZOMG with damage stages. Bursts of 10 frames, 180 ticks apart, so bloons enter at the path start and
  leak at the path end. 30 frames at 1x, then 10 at 2x (12 ticks per frame).
* **Fortified bloons** do not exist in BTD Battles 1: there is no such art or property in the v6.24 data.

Protocol (Caltech / CityPersons): every bloon with some of its silhouette on screen is truth. Its visible fraction
is rasterised in draw order, minus occluders. Bloons less than 65 % visible are don't-care: neither a miss nor,
when detected, a false positive. Also reported:

* recall per visibility band;
* a 30 % protocol;
* the strict "every centre-visible bloon" protocol;
* 1x vs 2x;
* path ends (within 14 units of the field edge);
* per type.

| detector, bench | recall | precision | type acc. | CPU per frame (slower side's detection) | wall ms per frame (load) |
|---|---|---|---|---|---|
| main before (blob + NCC), old bench (round 14, spaced) | 0.69 | 0.907 | 0.725 | – | 72.8 |
| blob + NCC (`detector="ncc"`), new bench | 0.787 | 0.887 | 0.714 | 148 ms | 254 (load 41 on 16 cores) |
| **pursuit, new bench** | **0.956** | **0.928** | **0.993** | 117 ms | 238 (load 111 on 16 cores) |

More pursuit numbers on the new bench:

* **Other protocols.** 30 % protocol: recall 0.862, precision 0.971, type 0.981. Strict: recall 0.489,
  precision 0.969.
* **Recall by visible fraction.** 0–0.3: 0.54. 0.3–0.5: 0.87. 0.5–0.65: 0.93. 0.65–0.8: 0.92. 0.8–1: 0.96.
* **Speed.** 1x: recall 0.958, precision 0.932. 2x: recall 0.953, precision 0.923.
* **Path ends.** Recall 1.0 (9 bloons).
* **Variant accuracy** (type + camo + regrow): 0.966.
* **Position error:** 0.74 units.
* **Tracked Observation:** the same as the detections.
* **Per type recall.** Red, Blue, Green, Pink, Yellow, Rainbow, Ceramic, Lead and BFB are each ≥ 0.97. Black
  0.94. Zebra 0.91. White 0.65 (white on the white path).

All timings were measured while other jobs loaded the machine (load average 40–110 on 16 cores), which roughly
doubles wall time. The CPU column is the load-independent part.

* **Pursuit's 117 ms** is the mean over the dense benchmark frames (100–160 bloons per side).
* **Profiled alone on the densest frames:** 82 ms CPU per side, at load 120.
* **10 Hz on the dense benchmark** needs about 100 ms CPU per side on free cores. This machine never had free
  cores during the measurements, so whether the pursuit detector reaches that is not measured.
* **10 Hz on the real-time loop** (below; early game, few bloons) holds: 9.99 Hz.

The benchmark test (`tests/screen/test_screen_bench.py`, slow) asserts:

* recall ≥ 0.92, precision ≥ 0.9, type ≥ 0.95 on the headline protocol;
* 2x recall ≥ 0.9;
* 30 % protocol: recall ≥ 0.83, precision ≥ 0.95;
* detection CPU < 150 ms;
* wall time < 150 ms × max(1, load per core).

## Send inference

`sends.py` (`SendInference`, called by `StateEstimator.update` every frame) fills `Observation.own_field_sends`
(the opponent's waves on our track) in the engine layout of `match/observation.py` (docs/decision/DESIGN.md §3:
`(first_tick, bloonset, bloon, spawned, quantity, new)`, finished waves listed once `new`, the wave spawning now
re-listed with `new` false), so `reactions.RushDetector` and `ReactionPolicy.observe` run on the live Observation as
they do in the simulator. The screen sees bloons, not the send queue, so the field is rebuilt from the own side's
tracks.

**Method** (details in the module docstring):

1. *Fresh spawns.* A track is a new bloon at our entrance when it lies on the send route (positions within 8 units
   of it are put on it), was first seen within about four frames of travel of the point where the route becomes
   visible (`entry_distance`: 28 units on the_rift, 50 on park: the entrances are off-field), got 10 units past that
   point, and moves like its type over at least three frames (slope 0.7-1.45 of the nominal speed, straight, every
   step forward). This rejects the three false-spawn sources the synthetic runs showed: pieces of a half-visible
   blimp read as small bloons (they crawl at the blimp's speed, or sit inside the body of a blimp of their speed),
   natural bloons leaving through the send entrance (park's natural route ends there: they move backwards), and
   tracks hopping between the bloons of a dense stream (they zigzag). A blimp's broken tracks are merged; a bloon
   sent behind a slow blimp, hidden under it, counts when it appears just ahead of the blimp's nose.
2. *Natural bloons out.* The natural schedule is exact relative to the round start (the float32 recurrence of
   `natural_wave_runtime`). The start lies between the last frame that read round r-1 on the HUD and the first that
   reads r, and is refined by fitting the schedule to the spawns seen (synthetic: within 2 ticks of the engine's).
   Separate natural entrance (park, most two-entrance maps): spawns there are natural. Shared entrance (the_rift):
   a spawn matching an unused natural expectation of its type within 4 ticks is natural; one within 12 ticks of a
   natural spawn of its type is *near natural* (its wave needs 3 bloons, sets of fewer are never listed). Round start
   unknown (attached mid-round, HUD misread): waves of the round's natural types are *uncertain* and never listed.
3. *Waves.* Sent waves never interleave, so the spawns of one type form a wave while they fit one of its sets' spawn
   grid (`first + offset_k`, the float32 recurrence of `sent_wave_runtime`, 6 ticks of slack, missed bloons
   allowed, refitted from the earliest bloon as tracks are confirmed out of order). Grouped vs spaced is told by
   the gaps (a second bloon 3-12 ticks later, or none within two group gaps). A multi-bloon set needs two bloons
   before it is listed. The one-bloon pairs (CeramicSpaced1 / CeramicGroup1, MOAB, BFB, ZOMG) differ only in the
   first-spawn delay, invisible unless queued back to back: the cheaper is listed (a lower bound, as `RushDetector`
   prices). Sends cannot overlap (the next head starts after the previous wave's last spawn, and spawns after its
   first-spawn delay): two waves of different types that do drop the weaker (blimp first, then more bloons), and a
   spawn of the same type too soon after its type's last wave is a second track of that wave.
4. *Listing.* A wave is listed `new` once, at the frame it is identified; `spawned` follows the set's grid from
   `first_tick`, `quantity` is the set's. `OpponentEconomy.spend` / `eco` are called with its plain price and eco.

**`first_tick`** = `frame tick - 1 - distance / (speed x dt)` averaged over the track's frames past the entrance
edge (a new bloon does not move in its spawn tick; `bloon_speed` at the HUD round), then the median over the wave's
bloons of `tick - offset_k`. The frame tick is the live loop's: `round((t - start_t) x 60)` with `t` the capture
time on the game clock (`ObservationPipeline`), the same frame as `Observation.tick`, so the comparisons the decision
layer makes (`first_tick < tick`, cluster gaps) hold; an offset to the engine's own tick count does not matter.
Error sources: position error (0.7 units, about 1 tick for a Red, less for faster types); a missed first bloon of a
spaced set (one step late: 19-81 ticks); Bloon Boost (sent bloons x1.2: the age is overestimated by 17 %;
corrected when the measured speed is >= 1.12x nominal over 4+ clean frames, which the 2x frames rarely give); on
the real client also the capture time vs the game tick (display delay, a constant offset) and clock drift
(unmeasured).

**Synthetic validation** (`sendbench.py`). An engine match is played to 150 ticks before the start round, with
both sides' towers, huge lives and an opponent sending random sets from `SEND_POOL` (cheap to ZOMG, grouped and
spaced, a few with Bloon Boost) about every 5 s. The renderer draws the own side, the detector, tracker and
`SendInference` run on the frames, and the result is compared with the engine's own `own_field_sends`. A wave
counts as detected when a listed wave of the same bloon type has its first spawn within 90 ticks. Frames are 6
ticks apart (10 fps) at 1.3x scale with pixel noise 4 and capture jitter 4 ms, the same settings as the bloon bench.
Reproduce: `python -m bloonsim.screen.sendbench --map the_rift --start-round 6 --frames 1100` (also `--tpf`,
`--seed`, `--gap`, `--boosts`, `--out`).

| run | map, rounds, speed | true waves | detected | detected, cost >= 250 | `first_tick` err p90 (all / >= 250) | false waves |
|---|---|---|---|---|---|---|
| A | the_rift r6-10, 1x | 28 | 0.61 | 0.80 | 2 / 2 | 0 in 5 rounds |
| B | park r8-12, 1x | 27 | 0.74 | 0.82 | 21 / 6.2 | 1 in 5 rounds |
| C | the_rift r10-14, 2x (12 ticks/frame), boosts | 24 | 0.71 | 0.83 | 7.2 / 12.6 | 1 in 5 rounds |
| D | the_rift r16-19, 1x | 17 | 0.82 | 0.80 | 1 / 1 | 1 in 4 rounds |
| **pooled** | 96 waves, 19 rounds | 96 | **0.71** | **0.81** (30/37) | **6.0 / 5.1** | **1.6 per 10 rounds** |

Against the targets:

* *Detection, cost >= 250, right type:* 0.81, target 0.9, **not met**. Every detected wave has the right type
  up to the one-bloon pairs (set accuracy 1.00 for those pairs, 0.77 strict: a MOABSpaced1 is listed as MOABGroup1). Of
  the 7 missed 250+ waves, 3 were hidden behind a BFB camping on the entrance (Limits). One MOABGroup1 came back to
  back with a MOAB whose estimate was 19 ticks off and was taken as the same wave. Three were RainbowGroup1 next to
  a MOAB wave: in run D, one had its spawns found but the wave was dropped, and one was first seen 165+ units in;
  the one in C was not diagnosed. Without the BFB-hidden waves, runs A and B detect 17 of 18. Cost < 250: 0.64
  (BlackGroup1 0/4, WhiteGroup1 0/3, RedGroup1 2/6: stacking and the two-bloon rule).
* *`first_tick` error <= 6 ticks p90:* **met**. 250+: p50 1, p90 5.1, max 19. All detected waves: p50 1, p90
  6.0, max 37, 91 % within 6. Unboosted at 1x the p90 is 2-3 ticks. The tail comes from boosted waves (8 waves:
  p50 6, p90 12, mean -7.6, early because the correction rarely fires on 2x frames) and from spaced sets whose first
  bloon was missed (one step late, 29-37 ticks).
* *False waves <= 1 per 10 rounds:* 1.6 pooled, **not met** (A+B: 1 per 10). The false ones are a lone bloon
  are a RedGroup1 (C), a LeadGroup1 (B) and a WhiteSpaced1 (D): multi-bloon sets put together from tracks that
  passed the spawn checks without being a send (not diagnosed further).
* *Delay* from the first spawn to the listing: median 83 ticks (1.4 s), p90 135, against about 5 for the engine's
  field. 250+ median 87, p90 330 (blimps). Round start fitted within 2 ticks. The whole bench frame (render,
  detector, tracker, inference) is 130-150 ms.

**Limits.**

* *Delay.* A wave is listed 0.9-1.5 s (54-90 ticks, median) after its first spawn, against 4-5 ticks for the
  engine's field: the entrance is off-field (28 units on the_rift, 50 on park), a track must reach 10 units inside
  and show three frames of motion, a grouped / spaced pair needs a second bloon (or two group gaps without one), and a
  multi-bloon set needs two bloons. Blimps are found late (a BFB only once its centre is 20+ units inside: 4-7 s).
  `RushDetector` and `ReactionPolicy` get the wave that much later than in the simulator; the forks model the
  engine's timing.
* *Sends behind a slow blimp* (BFB, ZOMG crawl over the entrance for 10-20 s) are hidden under it and seen only
  when they overtake it, often too far along the route, or among the blimp's pieces: most are missed.
* *Heavily stacked groups* (RedGroup1: 4.7 units apart, under the detector's 4.5-unit same-type merge) often give
  one track per group, and a lone bloon of a multi-bloon set is never listed: such waves are missed (cheap ones).
* *A missed first bloon* of a spaced set puts `first_tick` one step late (19-81 ticks); the one-bloon pairs are
  listed as the cheaper set (an observer cannot tell them apart unless they come back to back).
* *Natural overlap.* On a shared entrance a sent bloon within 4 ticks of an unused natural expectation of its type
  is taken as natural; near-natural waves need three bloons. When the round start is unknown (attached mid-round,
  HUD round misread, generated rounds past the file's 43) the round's natural types are withheld for that round.
* *Not modelled:* opponent towers changing natural bloons (Cobra rank-ups), slowing towers near the entrance (a
  slowed bloon fails the motion check), Bloon Boost when the measured speed is noisy (then `first_tick` is early by
  up to 17 % of the bloon's age at first sight), the camo / regrow price (the plain price is booked).
* *Real client* (LIVE_CALIBRATION.md 6c): the tick clock (`round((t - start_t) x 60)` vs the game's own ticks over
  minutes), the display delay of a captured frame, the HUD round changing on the start tick, each map's entry
  distance and the real bloon speeds are assumptions until measured.

## Real-time loop (synthetic)

`tests/screen/test_screen_live.py::test_estimator_keeps_10hz_while_20_actions_execute` runs a `RealtimeSimGame` on
the wall clock. It is captured by `ThreadedCapture` at up to 15 Hz and read at 10 Hz by the estimator (process
mode). Meanwhile, `AsyncExecutor` runs 20 actions, each verified on later frames, decided in three waves from what
the loop booked:

1. place 3 towers and 2 sends;
2. upgrades, targeting and a send on the new tower ids;
3. more targeting, a sale and 3 sends.

The test checks that:

* the game ends exactly as the 20 actions say;
* the estimator booked the same towers;
* every actuator call on the loop thread stays under 5 ms;
* the loop keeps 10 Hz (or, on a machine too loaded to reach 10 Hz idle, 85 % of its idle rate).

Measured (load 60–80 on 16 cores):

| what | result |
|---|---|
| loop rate while the 20 actions run | 9.99 Hz (idle 7.1–10 Hz, depending on the load at that moment) |
| time the loop spends in actuator calls | max 0.15 ms per frame, mean 0.03 ms |
| click-to-screen (click → capture start of the first frame showing the effect) | mean 43 ms, p95 109 ms (bounded below by the capture period, about 67–100 ms; the simulated game applies a click on the next tick) |
| click-to-verified (click → that frame's Observation ready) | mean 171 ms, p95 234 ms |
| observation latency (capture start → Observation) | mean 108–144 ms, p90 135–192 ms. Stages: capture 21–30, wait 40–48, perceive 41–59, build 3–18 ms |
| reaction delay from the hook (p90, no decision or input time) | 9–12 ticks |

## Measured on synthetic frames

All numbers come from the bloonsim UI drawing with the real art on map `park`, Apple-silicon Mac.

| what | result |
|---|---|
| Calibration (1.3× scale, noise σ = 4) | field origin error 0.40 units, scale within 1 %, 2.9 s |
| HUD numbers (scale 0.8–1.37, JPEG q = 85) | cash, lives, income, round exact in tests. Benchmark over 30 frames: cash 100 %, lives and round 96.7 % (a missed read on the first frame only, then filtered) |
| OCR latency | about 7 ms for the four numbers, about 14 ms for the full HUD with widgets |
| Bloons, benchmark (round 24, every send type incl. MOAB-class, grouped and spaced, camo/regrow, 1x and 2x) | recall 0.956, precision 0.928, type 0.993, variant 0.966, position error 0.74 units (65 % protocol, section "Bloon perception") |
| Opponent towers | single-frame type accuracy 73–87 % when restricted to the loadout. Benchmark tracker: 3 of 4 identified |
| Latency per frame (process mode, dense benchmark, loaded machine) | wall mean 238 ms at load 111 on 16 cores. CPU: detection 117 ms (slower side), estimator thread 26 ms. Stages: canonical resample 16, HUD 27, bloons 219 (parallel), towers 6 ms |
| Closed loop (`SimGameWindow`) | place, 2× upgrade, targeting, send, power and sell all executed and verified |
| Real-time loop (`RealtimeSimGame`, async executor) | 10 Hz while 20 actions are executed and verified. Click-to-screen 43 ms, observation latency about 110–140 ms (section "Real-time loop") |

To reproduce: `python -m bloonsim.screen bench --frames 30`. The test files are `tests/screen/test_screen_*.py`;
the benchmark test is marked `slow`.

### Known weaknesses

* **Heavily stacked bloons:** recall is 0.54 for bloons less than 30 % visible (a grouped send drawn on top of
  itself). White on the white path is the weakest type (recall 0.65), then Zebra (0.91).
* **Duplicates and pieces:** false positives come mostly from:
  * a second detection of one bloon a few units away;
  * pieces of a half-visible MOAB-class bloon read as Ceramic or Red when the blimp itself isn't placed.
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
