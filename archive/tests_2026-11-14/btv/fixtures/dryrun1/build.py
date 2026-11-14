"""Builds the dry-run-1 fixtures of ``tests/btv/test_screenstate_dryrun1.py`` from shot 0004 of the phase-1 dry run
of 2026-10-27 (``screen_calibration/btv/shots/20261027_114729_0004_state_POPUP.png``: git-ignored, 2178x1540 px, a
1089x770-point window at backing scale 2): the game's "Quit Bloons TD Battles?  NO / YES" prompt that a second
recovery escape opened over the main menu. Same scheme as ``fixtures/dryrun0/build.py``:

* full-resolution crops (``CROPS``: the prompt's NO button with its crossed-hammers icon, the YES button with its
  tick, and the main menu's own crossed-hammers icon top-left, dimmed behind the prompt: the look-alike that won
  ``POPUP.no`` before the popup region existed), each under 150 KB, offsets in ``crops.json``;
* the whole frame downscaled to the window's point size (1089x770, JPEG quality 80).

Usage (read-only on the screenshot; writes next to this file)::

    python3 -I tools/venv_run.py . tests/btv/fixtures/dryrun1/build.py screen_calibration/btv/shots
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SHOT = "20261027_114729_0004_state_POPUP.png"
#: name -> (screenshot, x0, y0, x1, y1) in frame px of the 2178x1540 capture
CROPS = {
    "popup_no": (SHOT, 380, 930, 960, 1180),
    "popup_yes": (SHOT, 1200, 930, 1760, 1180),
    "menu_hammers": (SHOT, 0, 180, 160, 340),
}
FRAMES = {"frame_popup": SHOT}
FRAME_SIZE = (2178, 1540)
POINT_SIZE = (1089, 770)
MAX_BYTES = 150_000


def build(shots: Path, out: Path = HERE) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    meta: dict = {"source": SHOT, "frame_size": list(FRAME_SIZE), "crops": {}, "frames": {}}
    for name, (shot, x0, y0, x1, y1) in CROPS.items():
        im = Image.open(shots / shot).convert("RGB")
        assert im.size == FRAME_SIZE, (shot, im.size)
        p = out / f"{name}.png"
        im.crop((x0, y0, x1, y1)).save(p, optimize=True)
        assert p.stat().st_size < MAX_BYTES, (p, p.stat().st_size)
        meta["crops"][name] = {"shot": shot, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
    for name, shot in FRAMES.items():
        im = Image.open(shots / shot).convert("RGB").resize(POINT_SIZE, Image.LANCZOS)
        p = out / f"{name}.jpg"
        im.save(p, quality=80, optimize=True)
        meta["frames"][name] = {"shot": shot, "size": list(POINT_SIZE), "jpeg_quality": 80}
    (out / "crops.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return meta


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(build(Path(sys.argv[1])), indent=1))
