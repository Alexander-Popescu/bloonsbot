"""Screen layer: window geometry, calibration, HUD layouts, and turning bot actions into clicks.  [IO]

Modules (docs/io/README.md):

* ``geometry``   -- coordinate frames: screen points <-> frame px <-> canonical px <-> side-local sim units.
* ``calibrate``  -- find both fields (and the scale) by matching the map art; find HUD anchors.
* ``layout``     -- HUD layouts (``sim_ui`` exact, ``tablet`` / ``live_guess``) in canonical px.
* ``readers``    -- ``text`` (bitmap-font OCR, used by the lobby picker).
* ``actuator``   -- action -> click plan, execution with verification; dry-run backend.
* ``live``       -- the stamped-observation loop pieces (freshness log, async executor wiring).
* ``backends``   -- macOS capture / input via CoreGraphics (ctypes); never used by the tests.
* ``art`` / ``imaging`` / ``templates`` -- extracted art, image helpers, normalised cross-correlation.
* ``__main__``   -- ``python -m bloonsim.screen`` (calibrate, doctor, capture).

The game state comes from the memory feed (``bloonsim.live``); the old screen-perception path (estimator, field /
tower / HUD readers, synthetic frames, bench, the annotate / read / dryrun / live / bench commands) is archived in
``archive/screen_perception/``.

Importing this package never imports pygame and never touches the screen.
"""
