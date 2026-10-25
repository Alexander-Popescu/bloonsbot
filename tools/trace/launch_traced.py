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
* ``--no-recorder``: no ``DYLD_INSERT_LIBRARIES`` (an inherited one is removed) and ``BTDB_TRACE_DISABLE=1`` (the
  dylib does nothing when it is set), so nothing can be recorded.

Function API (the Battles TV auto-recorder, ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1a):
``launch(dir, every, ring, recorder) -> bloonsim.btv.process.GameProcess``; ``main`` calls it. Overrides for tests
(a stub script standing in for the game): ``$BTDB_APP_BIN`` (the game binary) and ``$BTDB_RECORDER_DYLIB``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    from bloonsim.btv.process import GameProcess, LaunchError, RecorderLog
except ImportError:  # run as a plain script (python3 tools/trace/launch_traced.py): the repo root is not on sys.path
    sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
    from bloonsim.btv.process import GameProcess, LaunchError, RecorderLog

APP = os.path.expanduser("~/Library/Application Support/Steam/steamapps/common/Bloons TD Battles/BTDB-Steam.app")
APP_BIN = os.path.join(APP, "Contents", "MacOS", "BTDB-Steam")
DYLIB = os.path.join(HERE, "build", "btdb_recorder.dylib")
#: test overrides of APP_BIN / DYLIB (read at each launch)
APP_BIN_ENV = "BTDB_APP_BIN"
DYLIB_ENV = "BTDB_RECORDER_DYLIB"


def app_bin() -> str:
    """The game binary: ``$BTDB_APP_BIN`` when set (tests), else :data:`APP_BIN`."""
    return os.environ.get(APP_BIN_ENV) or APP_BIN


def dylib_path() -> str:
    """The recorder dylib: ``$BTDB_RECORDER_DYLIB`` when set (tests), else :data:`DYLIB`."""
    return os.environ.get(DYLIB_ENV) or DYLIB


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


def build_env(dir: str, every: int, ring: str, recorder: bool, allow_private_match: bool = False,
              base: dict | None = None) -> dict:
    """The game's environment: ``base`` (default ``os.environ``) plus the Steam ids, and either the recorder's
    variables (``ring`` already checked by :func:`ring_env`) or, without the recorder, no ``DYLD_INSERT_LIBRARIES``
    and ``BTDB_TRACE_DISABLE=1``. ``BTDB_TRACE_ALLOW_ONLINE`` is never inherited."""
    env = dict(os.environ if base is None else base)
    env["SteamAppId"] = STEAM_APP_ID
    env["SteamGameId"] = STEAM_APP_ID
    env.pop("BTDB_TRACE_ALLOW_ONLINE", None)  # never inherited; only the explicit flag below sets it
    if recorder:
        env["DYLD_INSERT_LIBRARIES"] = dylib_path()
        env["BTDB_TRACE_DIR"] = dir
        env["BTDB_TRACE_EVERY"] = str(max(1, every))
        env["BTDB_TRACE_RING"] = ring
        if allow_private_match:
            env["BTDB_TRACE_ALLOW_ONLINE"] = "private"
    else:
        env.pop("DYLD_INSERT_LIBRARIES", None)
        env["BTDB_TRACE_DISABLE"] = "1"
    return env


def _spawn(argv: list[str], cwd: str, env: dict) -> subprocess.Popen:
    return subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def launch(dir: str = DEFAULT_DIR, every: int = 1, ring: str = DEFAULT_RING, recorder: bool = True, *,
           allow_private_match: bool = False) -> GameProcess:
    """Start the game (directly, not through Steam; no debugger) and return its :class:`GameProcess`. With the
    recorder, ``<dir>`` is created and the process's :class:`RecorderLog` starts at the current end of
    ``<dir>/recorder.log`` (only this session's lines). Raises ``ValueError`` for a bad ring name and
    :class:`LaunchError` when the binary or the dylib is missing (nothing is started then)."""
    ring = ring_env(ring)
    binary = app_bin()
    if not os.path.exists(binary):
        raise LaunchError(f"game binary not found: {binary}")
    if recorder:
        if not os.path.exists(dylib_path()):
            raise LaunchError(f"recorder not built: run tools/trace/build.py ({dylib_path()} missing)")
        os.makedirs(dir, exist_ok=True)
    env = build_env(dir, every, ring, recorder, allow_private_match)
    log = RecorderLog.at_end(os.path.join(dir, "recorder.log")) if recorder else None
    p = _spawn([binary], os.path.dirname(binary), env)
    return GameProcess(p, dir=dir, recorder=recorder, ring=ring, log=log,
                       launch_kwargs=dict(dir=dir, every=every, ring=ring, recorder=recorder,
                                          allow_private_match=allow_private_match))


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

    def traces() -> set[str]:  # the recorder writes to <dir>/battles_tv/ and <dir>/validation/ (older: <dir>/)
        out = set()
        for sub in ("", "battles_tv", "validation"):
            d = os.path.join(a.dir, sub)
            if os.path.isdir(d):
                out |= {os.path.join(d, f) for f in os.listdir(d) if f.endswith(".btrace")}
        return out

    before = traces()
    if a.allow_private_match and not a.no_recorder and os.path.exists(app_bin()) and os.path.exists(dylib_path()):
        print("WARNING: live online recording enabled for a PRIVATE match against your own second account only. "
              "Never queue for matchmaking in this session.")
    t0 = time.time()
    try:
        p = launch(a.dir, a.every, ring, not a.no_recorder, allow_private_match=a.allow_private_match)
    except LaunchError as e:
        print(e)
        return 2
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
