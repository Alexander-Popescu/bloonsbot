"""Open the game and walk the owner through the lobby / HUD screenshots the live bot needs -- read-only.  [IO]

No input is ever sent to the game: this tool only launches it (through Steam) and captures its window while you
bring up each screen yourself. The shots land where ``bloonsim.live.lobby`` and the layout work look for them::

    screen_calibration/lobby/<name>.png     one PNG per screen (lossless, the whole game window)
    screen_calibration/lobby/shots.json     per shot: window x / y / w / h (points), backing scale, frame px, time

Usage (from the repo root)::

    python3 -I tools/venv_run.py . tools/take_lobby_shots.py              # launch the game, then the guided loop
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --no-launch  # the game is already open
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --only lobby_loadout.png in_match.png
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --list       # just print the list

At each prompt: Enter = capture, ``r`` = retake the last one, ``s`` = skip, ``q`` = quit (what is saved stays).
Keep the window at one size for the whole session (the click maps assume one frame size). The three disconnect
shots need the private match against your second account; skip them otherwise.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STEAM_URL = "steam://rungameid/444640"
DEFAULT_OUT = ROOT / "screen_calibration" / "lobby"

#: shots beyond the lobby state machine's own list: the Mortar's target button (the aim actuator's `aim` placeholder),
#: and the two flag-sign screens (ACCOUNT_SAFETY §5 item 8)
EXTRA_SHOTS: tuple[tuple[str, str], ...] = (
    ("in_match_mortar_target.png", "a match with a Mortar placed and SELECTED: its upgrade panel open so the target "
                                   "button (the one that opens the aim screen) is visible"),
    ("in_match_mortar_aim_screen.png", "the Mortar's aim screen itself (after the target button): the reticle over "
                                       "the map, before any click"),
    ("weekly_leaderboard.png", "the Weekly Competition leaderboard as this account sees it (flag check: a flagged "
                               "account sees 'No data found')"),
    ("settings_version.png", "the settings screen with the version string visible (flag check: a flagged account's "
                             "version string has a space in it)"),
)


def shot_list() -> list[tuple[str, str]]:
    from bloonsim.live.lobby import SCREENS

    shots = [(s.screenshot, s.shows) for s in SCREENS]
    seen = {n for n, _ in shots}
    shots += [x for x in EXTRA_SHOTS if x[0] not in seen]
    return shots


def launch_game() -> None:
    print(f"launching the game through Steam ({STEAM_URL}) ...", flush=True)
    subprocess.run(["open", STEAM_URL], check=False)


def wait_for_window(timeout_s: float) -> dict:
    from bloonsim.screen import backends as B

    t0 = time.monotonic()
    while True:
        w = B.find_game_window()
        if w is not None:
            return w
        if time.monotonic() - t0 > timeout_s:
            raise SystemExit("game window not found; start the game, then rerun with --no-launch "
                             "(tools/record_frames.py --list-windows shows the windows seen)")
        time.sleep(1.0)


def capture(cap, out: Path, name: str) -> dict:
    from bloonsim.screen.imaging import save_png

    frame, win = cap.grab()
    save_png(out / name, frame)
    return {"file": name, "wall": round(time.time(), 3), "x": win.x_pt, "y": win.y_pt, "w": win.w_pt, "h": win.h_pt,
            "scale": win.backing_scale, "frame_w": int(frame.shape[1]), "frame_h": int(frame.shape[0])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output dir (default {DEFAULT_OUT})")
    ap.add_argument("--no-launch", action="store_true", help="do not launch the game (it is already open)")
    ap.add_argument("--only", nargs="*", default=None, help="take only these shots (file names)")
    ap.add_argument("--list", action="store_true", help="print the shot list and exit")
    ap.add_argument("--cli", action="store_true", help="capture with the screencapture CLI instead of Quartz")
    ap.add_argument("--wait", type=float, default=180.0, help="seconds to wait for the game window")
    a = ap.parse_args(argv)

    shots = shot_list()
    if a.only:
        wanted = set(a.only)
        unknown = wanted - {n for n, _ in shots}
        if unknown:
            raise SystemExit(f"unknown shot names: {sorted(unknown)}")
        shots = [s for s in shots if s[0] in wanted]
    if a.list:
        for i, (name, shows) in enumerate(shots, 1):
            print(f"{i:2d}. {name}: {shows}")
        return 0

    from bloonsim.screen import backends as B

    if not a.no_launch:
        launch_game()
    w = wait_for_window(a.wait)
    cap = B.ScreencaptureCapture(int(w["id"])) if a.cli else B.QuartzCapture(int(w["id"]))
    a.out.mkdir(parents=True, exist_ok=True)
    index_path = a.out / "shots.json"
    index: dict = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    print(f"game window {w.get('owner', '')!s} id {w['id']}; shots go to {a.out}")
    print("Enter = capture, r = retake, s = skip, q = quit\n")

    done = 0
    i = 0
    while i < len(shots):
        name, shows = shots[i]
        mark = " (exists, Enter overwrites)" if (a.out / name).exists() else ""
        print(f"[{i + 1}/{len(shots)}] {name}{mark}\n    bring up: {shows}")
        try:
            ans = input("    > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if ans == "q":
            break
        if ans == "s":
            i += 1
            continue
        if ans == "r":
            i = max(0, i - 1)
            continue
        try:
            row = capture(cap, a.out, name)
        except RuntimeError as exc:  # window gone / no screen-recording permission
            print(f"    capture failed: {exc}")
            continue
        index[name] = {**row, "shows": shows}
        index_path.write_text(json.dumps(index, indent=1), encoding="utf-8")
        print(f"    saved {a.out / name} ({row['frame_w']}x{row['frame_h']} px, window {row['w']}x{row['h']} pt, "
              f"scale {row['scale']})")
        done += 1
        i += 1

    missing = [n for n, _ in shots if not (a.out / n).exists()]
    print(f"\n{done} captured this run; {len(shots) - len(missing)}/{len(shots)} present in {a.out}")
    if missing:
        print("still missing: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
