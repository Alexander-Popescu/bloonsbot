"""Builds the dry-run-0 fixtures of ``tests/btv/test_screenstate_dryrun0.py`` from the screenshots of the first real
phase-0 dry run (2026-10-26, ``screen_calibration/btv/dryrun0/20261026_220114``: git-ignored, 2178x1540 px each, a
1089x770-point window at backing scale 2). The screenshots themselves are too big for the repo; this keeps:

* full-resolution crops of the regions the detector decides on (``CROPS``: the Battles TV and quick-play icons of the
  main menu, the news title banner sliding out under it, the "BATTLES NEWS" banner and the BACK button of the news
  panel), each under 150 KB, with their offsets in ``crops.json`` so a test can paste them back onto an empty
  2178x1540 canvas at their original place (the detector's UI scale is guessed from the frame size);
* one main-menu frame (shot 07) and one news frame (shot 04) downscaled to the window's point size (1089x770, JPEG
  quality 80): the whole-frame check at backing scale 1, with everything else on the screen as look-alikes.

Usage (read-only on the screenshots; writes next to this file)::

    python3 -I tools/venv_run.py . tests/btv/fixtures/dryrun0/build.py screen_calibration/btv/dryrun0/20261026_220114
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
#: name -> (screenshot, x0, y0, x1, y1) in frame px of the 2178x1540 capture
CROPS = {
    "menu_battles_tv": ("shot_07_MAIN_MENU.png", 1360, 1060, 1620, 1300),
    "menu_quick_play": ("shot_07_MAIN_MENU.png", 560, 660, 800, 880),
    "menu_news_banner_leaving": ("shot_07_MAIN_MENU.png", 780, 1250, 1400, 1400),
    "news_banner": ("shot_04_UNKNOWN.png", 780, 50, 1400, 200),
    "news_back": ("shot_04_UNKNOWN.png", 20, 1290, 260, 1530),
}
FRAMES = {"frame_menu": "shot_07_MAIN_MENU.png", "frame_news": "shot_04_UNKNOWN.png"}
FRAME_SIZE = (2178, 1540)
POINT_SIZE = (1089, 770)
MAX_BYTES = 150_000


def build(shots: Path, out: Path = HERE) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    meta: dict = {"source": shots.name, "frame_size": list(FRAME_SIZE), "crops": {}, "frames": {}}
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
