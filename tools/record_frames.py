"""Record the game window to disk with timestamps -- read-only: no input of any kind is sent.  [IO]

For the real-client calibration plan (docs/io/LIVE_CALIBRATION.md): frames of BTD Battles at known moments, to
build the real layout, calibrate, and measure perception (and its latency) offline against hand labels. This tool
only *captures*: it imports the capture classes of ``bloonsim.screen.backends`` (``QuartzCapture``, or the
``screencapture`` CLI with ``--cli``) and nothing that can move the mouse or press a key.

Output directory::

    meta.json          what was recorded (label, map, notes, window, machine, start time, settings)
    index.jsonl        one line per captured frame: i, file (null when the image was dropped), t_capture_start /
                       t_capture_end (monotonic s), wall (Unix time), capture_ms, window x / y / w / h
                       (points), scale, frame w / h
    frame_000000.png   the frames (lossless)

Frames are written on a separate thread so capture timing stays regular; when the disk falls behind, frames
are dropped (counted in meta.json, never silently). A full-window PNG is about 2-4 MB: 60 s at 5 Hz is about
1 GB. Recordings belong in ``screen_calibration/`` (git-ignored, local only).

Usage (from the repo root, through tools/venv_run.py)::

    record_frames.py --list-windows                                   # find the game window
    record_frames.py --out screen_calibration/rec/park_r1 --seconds 20 --hz 5 --map park --label "round 1"
    record_frames.py --out ... --frames 1                             # one still
    record_frames.py --out ... --seconds 30 --hz 10 --cli             # screencapture CLI fallback (slow)
    record_frames.py --out ... --seconds 10 --hz 30                   # capture timing (most images dropped)
"""

from __future__ import annotations

import argparse
import json
import platform
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _writer(q: queue.Queue, out: Path, index: Any, stats: dict) -> None:
    from bloonsim.screen.imaging import save_png

    while True:
        item = q.get()
        if item is None:
            return
        frame, row = item
        save_png(out / row["file"], frame)
        index.write(json.dumps(row) + "\n")
        index.flush()
        stats["saved"] += 1


def record(out: Path, *, seconds: float | None, frames: int | None, hz: float, cli: bool, window_id: int | None,
           meta_extra: dict) -> dict:
    from bloonsim.screen import backends as B

    w = None
    if window_id is None:
        w = B.find_game_window()
        if w is None:
            raise SystemExit("game window not found (is the game running and on screen?); try --list-windows")
        window_id = int(w["id"])
    cap = B.ScreencaptureCapture(window_id) if cli else B.QuartzCapture(window_id)
    out.mkdir(parents=True, exist_ok=True)
    stats = {"captured": 0, "saved": 0, "dropped": 0, "errors": 0}
    q: queue.Queue = queue.Queue(maxsize=32)
    index = open(out / "index.jsonl", "a", encoding="utf-8")
    th = threading.Thread(target=_writer, args=(q, out, index, stats), daemon=True)
    th.start()
    meta = {"started_wall": time.time(), "window": w, "window_id": window_id, "capture": "screencapture" if cli
            else "quartz", "hz": hz, "seconds": seconds, "frames": frames, "machine": platform.platform(),
            "python": platform.python_version(), **meta_extra}
    period = 1.0 / hz if hz > 0 else 0.0
    dropped_rows: list[dict] = []
    t0 = time.monotonic()
    nxt = t0
    i = 0
    try:
        while True:
            if seconds is not None and time.monotonic() - t0 >= seconds:
                break
            if frames is not None and i >= frames:
                break
            ta = time.monotonic()
            wall = time.time()
            try:
                frame, win = cap.grab()
            except RuntimeError as exc:  # window gone / permission: note it and stop
                stats["errors"] += 1
                meta["error"] = str(exc)
                break
            tb = time.monotonic()
            stats["captured"] += 1
            row = {"i": i, "file": f"frame_{i:06d}.png", "t_capture_start": round(ta, 6), "t_capture_end": round(tb, 6),
                   "wall": round(wall, 6), "capture_ms": round(1000 * (tb - ta), 2), "x": win.x_pt, "y": win.y_pt,
                   "w": win.w_pt, "h": win.h_pt, "scale": win.backing_scale, "frame_w": int(frame.shape[1]),
                   "frame_h": int(frame.shape[0])}
            try:
                q.put_nowait((frame, row))
            except queue.Full:  # the disk is behind: keep the timing row, drop the image
                stats["dropped"] += 1
                dropped_rows.append({**row, "file": None})
            i += 1
            if i % 25 == 0:
                print(f"{i} frames, {stats['saved']} saved, {stats['dropped']} dropped", flush=True)
            nxt += period
            rest = nxt - time.monotonic()
            if rest > 0:
                time.sleep(rest)
            else:
                nxt = time.monotonic()
    except KeyboardInterrupt:
        meta["interrupted"] = True
    finally:
        q.put(None)
        th.join()
        for row in dropped_rows:  # capture timing of the frames whose image was dropped (file: null)
            index.write(json.dumps(row) + "\n")
        index.close()
        meta.update({"duration_s": round(time.monotonic() - t0, 3), **stats})
        (out / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    return meta


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", help="output directory (created; index.jsonl is appended to)")
    p.add_argument("--seconds", type=float, default=None)
    p.add_argument("--frames", type=int, default=None, help="stop after this many frames")
    p.add_argument("--hz", type=float, default=5.0, help="capture rate (default 5)")
    p.add_argument("--cli", action="store_true", help="use the screencapture CLI instead of CoreGraphics")
    p.add_argument("--window-id", type=int, default=None, help="capture this window id (see --list-windows)")
    p.add_argument("--map", default=None, help="map being played (metadata)")
    p.add_argument("--side", default=None, help="the bot's map side on screen, left / right (metadata)")
    p.add_argument("--label", default="", help="what is on screen, e.g. 'round 12, upgrade panel open'")
    p.add_argument("--list-windows", action="store_true")
    a = p.parse_args(argv)
    if a.list_windows:
        from bloonsim.screen import backends as B

        print("screen recording allowed:", B.screen_capture_allowed())
        print("game window guess:", B.find_game_window())
        print("game window anywhere (other Space / off-screen / minimised):", B.find_game_window(onscreen_only=False))
        for w in B.list_windows()[:40]:
            print("   ", w)
        return 0
    if not a.out:
        p.error("--out is required")
    if a.seconds is None and a.frames is None:
        p.error("give --seconds and/or --frames")
    meta = record(Path(a.out), seconds=a.seconds, frames=a.frames, hz=a.hz, cli=a.cli, window_id=a.window_id,
                  meta_extra={"map": a.map, "side": a.side, "label": a.label})
    print(json.dumps({k: meta.get(k) for k in ("captured", "saved", "dropped", "errors", "duration_s", "error")}))
    return 0 if not meta.get("errors") else 1


if __name__ == "__main__":
    sys.exit(main())
