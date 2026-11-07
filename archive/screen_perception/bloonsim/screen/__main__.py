"""``python -m bloonsim.screen <command>`` -- the screen layer's tools (docs/io/LIVE_CALIBRATION.md).

Offline (files only):
  calibrate --frame shot.png --map park [--layout tablet|live_guess|sim_ui|<json>] [--side left] [--out calib.json]
            [--overlay overlay.png] [--backing-scale 2] [--mirror-missing-field]
  annotate  --calib calib.json --frame shot.png --out overlay.png
  read      --calib calib.json --frame shot.png --loadout DartMonkey,TackTower,BananaFarm
  dryrun    --calib calib.json --frame shot.png --loadout ... --action "PlaceTower:DartMonkey:120:200" ...
  bench     [--map park] [--frames 20]            (synthetic accuracy / latency)
Live (touch the system; never run by the test suite):
  doctor    [--request] [--all-windows]            (permissions, game window; --all-windows: every window's
                                                    owner and size, never a non-game window's title)
  capture   --out shot.png                         (one screenshot of the game window)
  live      --calib calib.json --loadout ... [--seconds 30] [--latency-log lat.jsonl]
            (read-only: estimate at 10 Hz, print the observation latency and the reaction_delay_ticks it implies)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _gd() -> Any:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.locate import find_game_data_root

    return load_game_data(find_game_data_root())


def parse_action(text: str) -> Any:
    """``Kind:arg:arg`` -> action, e.g. ``PlaceTower:DartMonkey:120:200``, ``UpgradeTower:1:0``,
    ``SendBloons:PinkGroup1:camo``, ``ActivatePower:TrackPower_RedHotSpikes:120:160``, ``SetTargeting:1:Strong``."""
    from bloonsim.match import actions as A

    kind, *args = text.split(":")
    if kind == "PlaceTower":
        return A.PlaceTower(args[0], float(args[1]), float(args[2]))
    if kind == "UpgradeTower":
        return A.UpgradeTower(int(args[0]), int(args[1]))
    if kind == "SellTower":
        return A.SellTower(int(args[0]))
    if kind == "SetTargeting":
        return A.SetTargeting(int(args[0]), args[1])
    if kind == "SendBloons":
        return A.SendBloons(args[0], camo="camo" in args[1:], regrow="regrow" in args[1:])
    if kind == "ActivatePower":
        if len(args) >= 3:
            return A.ActivatePower(args[0], float(args[1]), float(args[2]))
        return A.ActivatePower(args[0])
    if kind == "CollectAt":
        return A.CollectAt(float(args[0]), float(args[1]))
    if kind == "UseAbility":
        return A.UseAbility(int(args[0]))
    raise ValueError(f"unknown action {text!r}")


def cmd_calibrate(a: argparse.Namespace) -> int:
    from bloonsim.screen.annotate import annotate
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.imaging import load_png, save_png
    from bloonsim.screen.layout import get_layout

    from bloonsim.screen.geometry import WindowInfo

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
    if a.overlay:
        save_png(a.overlay, annotate(frame, cal, _gd()))
        print("overlay", a.overlay)
    return 0


def cmd_annotate(a: argparse.Namespace) -> int:
    from bloonsim.screen.annotate import annotate
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.imaging import load_png, save_png

    save_png(a.out, annotate(load_png(a.frame), Calibration.load(a.calib), _gd()))
    return 0


def _summary(est: Any) -> str:
    o = est.observation
    lines = [f"t={est.t:.2f} round={o.round} phase={o.round_phase} cash={o.me.cash} income={o.me.income} "
             f"lives={o.me.lives} next_income_in={o.next_income_in:.1f}",
             f"  my bloons {len(o.my_board.bloons or ())}, opp bloons {len(o.opponent_board.bloons or ())}, "
             f"my towers {len(o.my_board.towers or ())}, opp towers {len(o.opponent_board.towers or ())}",
             f"  opp cash in {tuple(round(v) for v in est.opponent_cash_bounds)}, "
             f"income in {tuple(round(v) for v in est.opponent_income_bounds)}",
             f"  powers {[(p.power, p.uses_left, round(p.ready_in, 1)) for p in o.me.powers or ()]}",
             f"  timings ms {({k: round(v, 1) for k, v in est.timings_ms.items()})} flags {est.flags}"]
    return "\n".join(lines)


def _estimator(a: argparse.Namespace, cal: Any, gd: Any) -> Any:
    from bloonsim.screen.estimator import StateEstimator

    return StateEstimator(gd, cal, a.loadout.split(","), start_t=0.0)


def cmd_read(a: argparse.Namespace) -> int:
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.imaging import load_png

    gd = _gd()
    cal = Calibration.load(a.calib)
    est = _estimator(a, cal, gd)
    e = est.update(load_png(a.frame), 0.0, full=True)
    print(_summary(e))
    est.close()
    return 0


def cmd_dryrun(a: argparse.Namespace) -> int:
    from bloonsim.screen.actuator import ActionPlanner, DryRunBackend, Executor
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.imaging import load_png

    gd = _gd()
    cal = Calibration.load(a.calib)
    est = _estimator(a, cal, gd)
    e = est.update(load_png(a.frame), 0.0, full=True)
    backend = DryRunBackend(echo=True)
    ex = Executor(backend, ActionPlanner(cal, gd, est.loadout, est.powers), read=None, dry_run=True)
    for text in a.action or ():
        act = parse_action(text)
        print(f"# {act}")
        r = ex.execute(act, e)
        if not r.ok:
            print(f"#   not planned: {r.reason}")
    est.close()
    return 0


def cmd_bench(a: argparse.Namespace) -> int:
    from bloonsim.screen.bench import run_bench

    par: bool | str = {"thread": True, "process": "process", "none": False}[a.parallel]
    print(json.dumps(run_bench(_gd(), map_name=a.map, frames=a.frames, parallel=par), indent=1))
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


def cmd_live(a: argparse.Namespace) -> int:
    from bloonsim.screen import backends as B
    from bloonsim.screen.calibrate import Calibration

    gd = _gd()
    cal = Calibration.load(a.calib)
    w = B.find_game_window()
    if w is None:
        print("game window not found")
        return 1
    cap = B.ScreencaptureCapture(w["id"]) if a.cli else B.QuartzCapture(w["id"])
    frame, win = cap.grab()
    if (frame.shape[1], frame.shape[0]) != tuple(cal.geometry.frame_size):
        print(f"window size changed since calibration ({frame.shape[1]}x{frame.shape[0]} vs "
              f"{cal.geometry.frame_size}): recalibrate")
        return 1
    cal.geometry = cal.geometry.with_window(win)
    from bloonsim.screen.live import FreshnessLog, LiveLoop, ObservationPipeline, ThreadedCapture

    est = _estimator(a, cal, gd)
    tcap = ThreadedCapture(cap, hz=a.capture_hz)
    fresh = FreshnessLog(path=a.latency_log, every=0)
    pipe = ObservationPipeline(tcap, est, freshness=fresh, full_every=0)
    def show(s: Any) -> None:  # read-only: no executor, no input
        if s.seq % 10 == 0:
            st = s.stages_ms()
            print(f"{_summary(s.estimate)} | age {st['total']:.0f} ms (capture {st['capture']:.0f}, perceive "
                  f"{st['perceive']:.0f})", flush=True)

    loop = LiveLoop(pipe, None, hz=a.hz, on_frame=show)
    try:
        st = loop.run(seconds=a.seconds)
    finally:
        tcap.close()
        est.close()
        fresh.close()
    print(f"{st.frames} frames in {st.wall_s:.1f} s ({st.hz:.1f} Hz)")
    print("observation latency ms:", json.dumps(fresh.summary()))
    print("reaction_delay_ticks (p90 latency, no decision / input time):", fresh.reaction_delay_ticks())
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
    s.add_argument("--overlay")
    s.add_argument("--backing-scale", type=float, default=1.0,
                   help="image px per window point of the frame (2 on a Retina display: the real client's frames)")
    s.add_argument("--mirror-missing-field", action="store_true",
                   help="place a field that is not found (practice: the opponent's, under tape) at the mirror image "
                        "of the other (default: the layout's option mirror_missing_field)")
    s.set_defaults(fn=cmd_calibrate)
    s = sub.add_parser("annotate")
    s.add_argument("--calib", required=True)
    s.add_argument("--frame", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_annotate)
    for name, fn in (("read", cmd_read), ("dryrun", cmd_dryrun)):
        s = sub.add_parser(name)
        s.add_argument("--calib", required=True)
        s.add_argument("--frame", required=True)
        s.add_argument("--loadout", default="DartMonkey,TackTower,BananaFarm")
        if name == "dryrun":
            s.add_argument("--action", action="append")
        s.set_defaults(fn=fn)
    s = sub.add_parser("bench")
    s.add_argument("--map", default="park")
    s.add_argument("--frames", type=int, default=20)
    s.add_argument("--parallel", choices=("thread", "process", "none"), default="process")
    s.set_defaults(fn=cmd_bench)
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
    s = sub.add_parser("live")
    s.add_argument("--calib", required=True)
    s.add_argument("--loadout", default="DartMonkey,TackTower,BananaFarm")
    s.add_argument("--seconds", type=float, default=30.0)
    s.add_argument("--cli", action="store_true")
    s.add_argument("--live", action="store_true", help="(reserved) arm real input; this command only reads")
    s.add_argument("--hz", type=float, default=10.0)
    s.add_argument("--capture-hz", type=float, default=15.0, help="capture thread rate (overlaps perception)")
    s.add_argument("--latency-log", default=None, help="JSON lines: per-frame capture / perceive / build ms")
    s.set_defaults(fn=cmd_live)
    a = p.parse_args(argv)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    sys.exit(main())
