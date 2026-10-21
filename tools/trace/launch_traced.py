"""Launch the real game with the trace recorder injected (DYLD_INSERT_LIBRARIES). The app itself is never modified.

    python3 tools/trace/launch_traced.py [--every N] [--dir DIR] [--ring NAME|off] [--no-recorder] [--wait]

* Builds nothing: run ``tools/trace/build.py`` first (it checks the dylib).
* Environment passed to the game: DYLD_INSERT_LIBRARIES, BTDB_TRACE_DIR, BTDB_TRACE_EVERY, BTDB_TRACE_RING,
  SteamAppId / SteamGameId = 444640 (so the Steam API initialises without relaunching through Steam; Steam must be
  running).
* The recorder writes ``<dir>/{battles_tv|validation}/btdb_*.btrace`` per match and ``<dir>/recorder.log``. It goes
  dormant (restores every hooked pointer, records nothing) when it detects a live online match.
* ``--ring`` (default ``btdb_live``): the shared-memory ring the recorder also writes every frame into (the live
  feed's low-latency channel, ``bloonsim.live.ring``); ``off`` = file channel only. ``recorder.log`` says
  ``ring <name> armed (<slots> x <kb> KiB)``.
* ``--wait`` waits for the game to exit and lists the traces written during the session.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.expanduser("~/Library/Application Support/Steam/steamapps/common/Bloons TD Battles/BTDB-Steam.app")
APP_BIN = os.path.join(APP, "Contents", "MacOS", "BTDB-Steam")
DYLIB = os.path.join(HERE, "build", "btdb_recorder.dylib")


def repo_game_data(rel: str) -> str:
    """``<repo root>/game_data/<rel>`` for the first directory above this file holding ``pyproject.toml`` where it
    exists (worktrees under ``<main checkout>/wt/`` use the main checkout's git-ignored copy), else the nearest
    root's."""
    roots, d = [], HERE
    while True:
        if os.path.isfile(os.path.join(d, "pyproject.toml")):
            roots.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    roots = roots or [os.path.abspath(os.path.join(HERE, "..", ".."))]
    for r in roots:
        if os.path.exists(os.path.join(r, "game_data", rel)):
            return os.path.join(r, "game_data", rel)
    return os.path.join(roots[0], "game_data", rel)


#: $BLOONSIM_TRACES overrides the repo's game_data/traces
DEFAULT_DIR = os.environ.get("BLOONSIM_TRACES") or repo_game_data("traces")
STEAM_APP_ID = "444640"
#: the recorder's default shared-memory ring (recorder.cpp ring_open; bloonsim.live.ring.DEFAULT_NAME)
DEFAULT_RING = "btdb_live"


def ring_env(value: str) -> str:
    """The BTDB_TRACE_RING value for ``--ring``: ``off`` or a segment name of 1-30 characters without '/' (a leading
    '/' is dropped, as the recorder does). Raises ValueError otherwise."""
    v = value.strip()
    if v == "off":
        return v
    v = v[1:] if v.startswith("/") else v
    if not v or len(v) > 30 or "/" in v:
        raise ValueError(f"--ring {value!r}: a name of 1-30 characters without '/', or 'off'")
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=DEFAULT_DIR, help="trace output directory")
    ap.add_argument("--every", type=int, default=1, help="record every N-th tick")
    ap.add_argument("--ring", default=DEFAULT_RING,
                    help="shared-memory ring name for the live feed (default btdb_live), or 'off' for the file only")
    ap.add_argument("--no-recorder", action="store_true", help="launch without the recorder (e.g. lldb checks only)")
    ap.add_argument("--wait", action="store_true", help="wait for the game to exit, then list new traces")
    ap.add_argument("--allow-private-match", action="store_true",
                    help="record (read-only) a live PRIVATE match against your own second account; never use it "
                         "for matchmaking / competitive games")
    a = ap.parse_args(argv)
    try:
        ring = ring_env(a.ring)
    except ValueError as e:
        print(e)
        return 2

    if not os.path.exists(APP_BIN):
        print(f"game binary not found: {APP_BIN}")
        return 2
    env = dict(os.environ)
    env["SteamAppId"] = STEAM_APP_ID
    env["SteamGameId"] = STEAM_APP_ID
    if not a.no_recorder:
        if not os.path.exists(DYLIB):
            print(f"recorder not built: run tools/trace/build.py ({DYLIB} missing)")
            return 2
        os.makedirs(a.dir, exist_ok=True)
        env["DYLD_INSERT_LIBRARIES"] = DYLIB
        env["BTDB_TRACE_DIR"] = a.dir
        env["BTDB_TRACE_EVERY"] = str(max(1, a.every))
        env["BTDB_TRACE_RING"] = ring
        env.pop("BTDB_TRACE_ALLOW_ONLINE", None)  # never inherited; only the explicit flag below sets it
        if a.allow_private_match:
            env["BTDB_TRACE_ALLOW_ONLINE"] = "private"
            print("WARNING: live online recording enabled for a PRIVATE match against your own second account only. "
                  "Never queue for matchmaking in this session.")
    def traces() -> set[str]:  # the recorder writes to <dir>/battles_tv/ and <dir>/validation/ (older: <dir>/)
        out = set()
        for sub in ("", "battles_tv", "validation"):
            d = os.path.join(a.dir, sub)
            if os.path.isdir(d):
                out |= {os.path.join(d, f) for f in os.listdir(d) if f.endswith(".btrace")}
        return out

    before = traces()
    t0 = time.time()
    p = subprocess.Popen([APP_BIN], cwd=os.path.dirname(APP_BIN), env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print(f"launched pid {p.pid}" + ("" if a.no_recorder else f" with the recorder; traces -> {a.dir}"))
    print(f"recorder log: {os.path.join(a.dir, 'recorder.log')}")
    if not a.no_recorder:
        print("ring: off (file channel only)" if ring == "off" else
              f"ring: {ring} (shared memory /{ring}; read it with python -m bloonsim.live.feed watch --channel ring)")
    print(f"lldb checks can attach with: python3 tools/trace/lldb_checks.py --pid {p.pid}")
    if not a.wait:
        return 0
    rc = p.wait()
    new = sorted(traces() - before)
    print(f"game exited (code {rc}) after {time.time() - t0:.0f} s; new traces:")
    for fp in new:
        print(f"  {fp}  ({os.path.getsize(fp) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
