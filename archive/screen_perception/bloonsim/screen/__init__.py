"""Screen layer: read the game window into a ``bloonsim`` Observation, and turn bot actions into clicks.  [IO]

Modules (docs/io/README.md):

* ``geometry``   -- coordinate frames: screen points <-> frame px <-> canonical px <-> side-local sim units.
* ``calibrate``  -- find both fields (and the scale) by matching the map art; find HUD anchors.
* ``layout``     -- HUD layouts (``sim_ui`` exact, ``live_guess`` provisional) in canonical px.
* ``readers``    -- ``text`` (font OCR), ``field`` (bloons), ``towers`` (tower type / tiers), ``hud`` (widgets).
* ``estimator``  -- fuses readings with the simulator's rules into an ``Estimate`` (Observation + bounds).
* ``actuator``   -- action -> click plan, execution with verification; dry-run backend.
* ``backends``   -- macOS capture / input via CoreGraphics (ctypes); never used by the tests.
* ``synth`` -- synthetic frames built on the bloonsim UI.
* ``__main__``   -- ``python -m bloonsim.screen`` (calibrate, annotate, read, dryrun, bench, doctor, capture, live).

Importing this package never imports pygame and never touches the screen.

[archived at bbeff39a] The package docstring as it was when the perception modules lived beside it; the surviving
modules (geometry, calibrate, layout, actuator, live, backends, art, imaging, templates, readers.text) stay in
``bloonsim/screen/``.
"""
