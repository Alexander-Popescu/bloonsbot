"""``python -m bloonsim.screen <command>`` -- the screen layer's calibration tools (docs/io/LIVE_CALIBRATION.md).

Offline (files only):
  calibrate --frame shot.png --map park [--layout tablet|live_guess|sim_ui|<json>] [--side left] [--out calib.json]
            [--backing-scale 2] [--mirror-missing-field]
Live (touch the system; never run by the test suite):
  doctor    [--request] [--all-windows]            (permissions, game window; --all-windows: every window's
                                                    owner and size, never a non-game window's title)
  capture   --out shot.png [--cli]                 (one screenshot of the game window)

Archived with the screen-perception path (archive/screen_perception/bloonsim/screen/__main__.py, last ran at
bbeff39a): ``annotate`` and ``calibrate --overlay`` (annotate.py), ``read`` / ``dryrun`` / ``live`` (the estimator
and its readers), ``bench`` (bench.py). They need the archived modules.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def cmd_calibrate(a: argparse.Namespace) -> int:
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.geometry import WindowInfo
    from bloonsim.screen.imaging import load_png
    from bloonsim.screen.layout import get_layout

    frame = load_png(a.frame)
    lay = get_layout(a.layout)
    scales = (0.8, 0.9, 1.0, 1.1, 1.25) if lay.provisional else (1.0,)
    h, w = frame.shape[:2]
    # the window the frame was captured from: its size in points and the backing scale (live.run's refresh_window
    # keeps the scale and checks the size); the origin is set live
    win = WindowInfo(0.0, 0.0, w / a.backing_scale, h / a.backing_scale, a.backing_scale)
    cal = calibrate(frame, a.map, lay, my_map_side=a.side, anchor_scales=scales, window=win,
                    mirror_missing=True if a.mirror_missing_field else None)
    print(json.dumps({"k": cal.geometry.k, "px_per_unit": cal.geometry.px_per_unit,
                      "field_origin_canon": cal.geometry.field_origin, "field_scores": cal.field_scores,
                      "screen_left_side": cal.geometry.screen_left_side, "my_map_side": cal.my_map_side,
                      "anchors_found": cal.anchor_pos, "anchor_scores": cal.anchor_scores}, indent=1))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        cal.save(a.out)
        print("saved", a.out)
    return 0


def cmd_doctor(a: argparse.Namespace) -> int:
    from bloonsim.screen import backends as B

    if getattr(a, "request", False):
        print("requested:", B.request_permissions())
    print("screen recording allowed:", B.screen_capture_allowed())
    print("accessibility allowed:   ", B.accessibility_allowed(),
          "(not needed by the Battles TV auto-recorder: its input is delivered inside the game process)")
    wins = B.list_windows()
    w = B.pick_window(wins)
    print("game window:", w)
    for line in doctor_window_lines(wins, all_windows=getattr(a, "all_windows", False)):
        print(line)
    return 0


def doctor_window_lines(windows: list[dict[str, Any]], *, all_windows: bool = False) -> list[str]:
    """The window listing of ``doctor``: nothing beyond the game window by default (the user: "stop looking at any
    non btdb window"); with ``--all-windows`` every on-screen window, front to back, a non-game window as owner and
    size only (its title is the user's: a terminal's holds their working text)."""
    from bloonsim.screen import backends as B

    if not all_windows:
        return [] if B.pick_window(windows) is not None else [
            "    (no game window on screen; --all-windows lists every window's owner and size)"]
    out = []
    for x in windows:
        size = f"{float(x.get('w', 0)):.0f}x{float(x.get('h', 0)):.0f}"
        if B.is_game_window(x):
            out.append(f"    game  {x.get('owner')!r} {size} layer {x.get('layer')} title {x.get('title')!r}")
        else:
            out.append(f"    other {x.get('owner')!r} {size}")
    return out


def cmd_capture(a: argparse.Namespace) -> int:
    from bloonsim.screen import backends as B
    from bloonsim.screen.imaging import save_png

    w = B.find_game_window()
    if w is None:
        print("game window not found (is the game running and on screen?)")
        return 1
    cap = B.ScreencaptureCapture(w["id"]) if a.cli else B.QuartzCapture(w["id"])
    frame, win = cap.grab()
    save_png(a.out, frame)
    print("saved", a.out, frame.shape, win)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m bloonsim.screen", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("calibrate")
    s.add_argument("--frame", required=True)
    s.add_argument("--map", required=True)
    s.add_argument("--layout", default="live_guess")
    s.add_argument("--side", default=None, help="the map side the bot plays (default: screen-left field)")
    s.add_argument("--out")
    s.add_argument("--backing-scale", type=float, default=1.0,
                   help="image px per window point of the frame (2 on a Retina display: the real client's frames)")
    s.add_argument("--mirror-missing-field", action="store_true",
                   help="place a field that is not found (practice: the opponent's, under tape) at the mirror image "
                        "of the other (default: the layout's option mirror_missing_field)")
    s.set_defaults(fn=cmd_calibrate)
    s = sub.add_parser("doctor")
    s.add_argument("--request", action="store_true",
                   help="show the macOS permission dialogs so the host app appears under Privacy & Security")
    s.add_argument("--all-windows", action="store_true",
                   help="list every on-screen window (non-game windows: owner and size only, never the title)")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("capture")
    s.add_argument("--out", required=True)
    s.add_argument("--cli", action="store_true", help="use the screencapture CLI instead of CoreGraphics")
    s.set_defaults(fn=cmd_capture)
    a = p.parse_args(argv)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    sys.exit(main())
