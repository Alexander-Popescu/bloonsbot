"""Launch the real game with the trace recorder injected (DYLD_INSERT_LIBRARIES). The app itself is never modified.

    python3 tools/trace/launch_traced.py [--every N] [--dir DIR] [--ring NAME|off] [--no-recorder] [--wait]

* Builds nothing: run ``tools/trace/build.py`` first (it checks the dylib).
* Environment passed to the game: DYLD_INSERT_LIBRARIES, BTDB_TRACE_DIR, BTDB_TRACE_EVERY, BTDB_TRACE_RING,
  SteamAppId / SteamGameId = 444640 (so the Steam API initialises without relaunching through Steam; Steam must be
  running); only when asked: BTDB_TRACE_ALLOW_ONLINE, BTDB_TRACE_FEATURES, BTDB_HIDE (none of these three is ever
  inherited).
* The recorder writes ``<dir>/{battles_tv|validation}/btdb_*.btrace`` per match and ``<dir>/recorder.log``. It goes
  dormant (restores every hooked pointer, records nothing) when it detects a live online match.
* ``--ring`` (default ``btdb_live``): the shared-memory ring the recorder also writes every frame into (the live
  feed's low-latency channel, ``bloonsim.live.ring``); ``off`` = file channel only. ``recorder.log`` says
  ``ring <name> armed (<slots> x <kb> KiB)``.
* ``--wait`` waits for the game to exit and lists the traces written during the session.
* ``--no-recorder``: no ``DYLD_INSERT_LIBRARIES`` (an inherited one is removed) and ``BTDB_TRACE_DISABLE=1`` (the
  dylib does nothing when it is set), so nothing can be recorded.
* ``--features LIST``: ``BTDB_TRACE_FEATURES`` (``trace,ring,screen,input,replay,harvest``; default unset =
  ``trace,ring,screen``). The Battles TV auto-recorder launches with ``screen,input`` (dry runs: nothing recorded,
  menus navigated by the dylib's in-process input) or ``trace,ring,screen,input`` (armed runs); design section 1g.
  The headless harvest (``python -m bloonsim.btv harvest``) launches with ``replay,harvest``
  (docs/live/BTV_HEADLESS_2026-10-29.md).
* ``--hide MODE`` (btv-hide, with the recorder only): ``BTDB_HIDE`` = ``none`` / ``policy`` / ``hide`` /
  ``offscreen`` / ``invisible``, the hidden game window (``recorder.cpp`` "hidden game window";
  docs/live/BTV_HEADLESS_2026-10-29.md "Hidden window"); default unset = ``none``. ``invisible`` (the harvest's
  default) keeps the window ordered in below the desktop picture and off screen; ``policy`` makes this game quit
  (2026-10-29). Never inherited from this process's environment.

Function API (the Battles TV auto-recorder, ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1a):
``launch(dir, every, ring, recorder, *, features=None) -> bloonsim.btv.process.GameProcess``; ``main`` calls it.
Overrides for tests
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


#: the recorder's feature names (``BTDB_TRACE_FEATURES``, recorder.cpp ``parse_features``)
FEATURES = ("trace", "ring", "screen", "input", "replay", "harvest")


def features_env(value: str) -> str:
    """The BTDB_TRACE_FEATURES value for ``features``: a comma list of :data:`FEATURES` (blanks dropped, duplicates
    removed, order kept). Raises ValueError for an empty list or an unknown name."""
    out: list[str] = []
    for tok in str(value).split(","):
        t = tok.strip()
        if not t:
            continue
        if t not in FEATURES:
            raise ValueError(f"--features {value!r}: unknown feature {t!r} (known: {', '.join(FEATURES)})")
        if t not in out:
            out.append(t)
    if not out:
        raise ValueError(f"--features {value!r}: no feature named")
    return ",".join(out)


#: the recorder's hidden-window modes (``BTDB_HIDE``, recorder.cpp ``hide_open``); ``none`` = today's window
HIDE_MODES = ("none", "policy", "hide", "offscreen", "invisible")


def hide_env(value: str) -> str:
    """The BTDB_HIDE value for ``hide``: one of :data:`HIDE_MODES` (blanks dropped, any case). Raises ValueError."""
    v = str(value).strip().lower()
    if v not in HIDE_MODES:
        raise ValueError(f"--hide {value!r}: one of {', '.join(HIDE_MODES)}")
    return v


def build_env(dir: str, every: int, ring: str, recorder: bool, allow_private_match: bool = False,
              base: dict | None = None, features: str | None = None, hide: str | None = None) -> dict:
    """The game's environment: ``base`` (default ``os.environ``) plus the Steam ids, and either the recorder's
    variables (``ring`` already checked by :func:`ring_env`) or, without the recorder, no ``DYLD_INSERT_LIBRARIES``
    and ``BTDB_TRACE_DISABLE=1``. ``BTDB_TRACE_ALLOW_ONLINE`` and ``BTDB_TRACE_FEATURES`` are never inherited.

    ``features`` (with the recorder only): ``BTDB_TRACE_FEATURES`` (:func:`features_env`), e.g. the Battles TV
    postures ``screen,input`` (dry runs: the dylib navigates, nothing is recorded) and ``trace,ring,screen,input``
    (armed runs); an inherited ``BTDB_TRACE_DISABLE`` is removed then. ``None`` = the recorder's default
    (``trace,ring,screen``), today's environment exactly.

    ``hide`` (with the recorder only, btv-hide): ``BTDB_HIDE`` (:func:`hide_env`), the hidden game window of the
    headless harvest; ``None`` = unset (the recorder's ``none``: the window as today). Never inherited."""
    env = dict(os.environ if base is None else base)
    env["SteamAppId"] = STEAM_APP_ID
    env["SteamGameId"] = STEAM_APP_ID
    env.pop("BTDB_TRACE_ALLOW_ONLINE", None)  # never inherited; only the explicit flag below sets it
    env.pop("BTDB_TRACE_FEATURES", None)  # never inherited; only the explicit argument below sets it
    env.pop("BTDB_HIDE", None)  # never inherited; only the explicit argument below sets it
    if features is not None and not recorder:
        raise ValueError("features need the recorder dylib (recorder=True)")
    if hide is not None and not recorder:
        raise ValueError("hide needs the recorder dylib (recorder=True)")
    if recorder:
        env["DYLD_INSERT_LIBRARIES"] = dylib_path()
        # absolute: the game runs with cwd = the app bundle's MacOS directory, so a relative dir would land there
        # (dry run 1, 2026-10-27: recorder.log under BTDB-Steam.app/Contents/MacOS/game_data/traces/)
        env["BTDB_TRACE_DIR"] = os.path.abspath(dir)
        env["BTDB_TRACE_EVERY"] = str(max(1, every))
        env["BTDB_TRACE_RING"] = ring
        if allow_private_match:
            env["BTDB_TRACE_ALLOW_ONLINE"] = "private"
        if features is not None:
            env["BTDB_TRACE_FEATURES"] = features_env(features)
            env.pop("BTDB_TRACE_DISABLE", None)
        if hide is not None:
            env["BTDB_HIDE"] = hide_env(hide)
    else:
        env.pop("DYLD_INSERT_LIBRARIES", None)
        env["BTDB_TRACE_DISABLE"] = "1"
    return env


def _spawn(argv: list[str], cwd: str, env: dict) -> subprocess.Popen:
    return subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def launch(dir: str = DEFAULT_DIR, every: int = 1, ring: str = DEFAULT_RING, recorder: bool = True, *,
           allow_private_match: bool = False, features: str | None = None, hide: str | None = None) -> GameProcess:
    """Start the game (directly, not through Steam; no debugger) and return its :class:`GameProcess`. With the
    recorder, ``<dir>`` is created and the process's :class:`RecorderLog` starts at the current end of
    ``<dir>/recorder.log`` (only this session's lines). ``features``: the recorder's feature set
    (:func:`build_env`; ``None`` = its default); ``hide``: ``BTDB_HIDE`` (``None`` = unset). Raises ``ValueError``
    for a bad ring name, feature list or hide mode and :class:`LaunchError` when the binary or the dylib is missing
    (nothing is started then). A relative ``dir`` is resolved against this process's working directory (the game's
    own cwd is the app bundle's)."""
    dir = os.path.abspath(dir)
    ring = ring_env(ring)
    if features is not None:
        if not recorder:
            raise ValueError("features need the recorder dylib (recorder=True)")
        features = features_env(features)
    if hide is not None:
        if not recorder:
            raise ValueError("hide needs the recorder dylib (recorder=True)")
        hide = hide_env(hide)
    binary = app_bin()
    if not os.path.exists(binary):
        raise LaunchError(f"game binary not found: {binary}")
    if recorder:
        if not os.path.exists(dylib_path()):
            raise LaunchError(f"recorder not built: run tools/trace/build.py ({dylib_path()} missing)")
        os.makedirs(dir, exist_ok=True)
    env = build_env(dir, every, ring, recorder, allow_private_match, features=features, hide=hide)
    log = RecorderLog.at_end(os.path.join(dir, "recorder.log")) if recorder else None
    p = _spawn([binary], os.path.dirname(binary), env)
    kw = dict(dir=dir, every=every, ring=ring, recorder=recorder, allow_private_match=allow_private_match,
              features=features)
    if hide is not None:  # (absent otherwise: the launch_kwargs of every existing posture stay as they were)
        kw["hide"] = hide
    return GameProcess(p, dir=dir, recorder=recorder, ring=ring, log=log, features=features, launch_kwargs=kw)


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
    ap.add_argument("--features", default=None,
                    help="the recorder's features, a comma list of trace,ring,screen,input (default: the recorder's "
                         "trace,ring,screen); input = the Battles TV auto-recorder's in-process input")
    ap.add_argument("--hide", default=None,
                    help="BTDB_HIDE: none, policy, hide, offscreen or invisible (the hidden game window; default unset "
                         "= none; invisible = below the desktop + off screen, still drawing; policy makes the game "
                         "quit)")
    a = ap.parse_args(argv)
    try:
        ring = ring_env(a.ring)
        features = features_env(a.features) if a.features is not None else None
        hide = hide_env(a.hide) if a.hide is not None else None
    except ValueError as e:
        print(e)
        return 2
    if features is not None and a.no_recorder:
        print("--features needs the recorder (drop --no-recorder)")
        return 2
    if hide is not None and a.no_recorder:
        print("--hide needs the recorder (drop --no-recorder)")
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
        p = launch(a.dir, a.every, ring, not a.no_recorder, allow_private_match=a.allow_private_match,
                   features=features, hide=hide)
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
