"""The game process of the Battles TV auto-recorder: launch, liveness, quit, crash, and the recorder's log.

Design: ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` section 1a. Standard library only (``tools/trace/
launch_traced.py`` imports this module when it runs under a plain ``python3``).

* :func:`launch` starts the game exactly as ``tools/trace/launch_traced.py`` does (that file's ``launch()``; this is
  a thin wrapper that loads it by path): dylib injection through ``DYLD_INSERT_LIBRARIES``, no debugger, nothing to
  detach. ``recorder=False`` is the no-dylib posture (``--no-recorder``): no ``DYLD_INSERT_LIBRARIES`` at all (an
  inherited one is removed) and ``BTDB_TRACE_DISABLE=1`` (the dylib returns at once when it is set,
  ``recorder.cpp`` ``recorder_init``). The auto-recorder's postures load the dylib with ``features=``
  (``BTDB_TRACE_FEATURES``): :data:`DRY_FEATURES` ``screen,input`` for the dry runs (no ``trace`` feature: no file,
  no ring, no FixedProcess hook, so a dry run cannot record anything; the dylib delivers the menu clicks in-process,
  design 1g) and :data:`ARMED_FEATURES` ``trace,ring,screen,input`` for ``run``. ``--allow-private-match`` is never
  passed by the auto-recorder.
* :class:`GameProcess` wraps the ``Popen``: ``pid``, :meth:`~GameProcess.alive`, :meth:`~GameProcess.quit`
  (SIGTERM, then SIGKILL after ``grace_s``), :meth:`~GameProcess.crashed` / :meth:`~GameProcess.status` (an exit
  nobody asked for), :meth:`~GameProcess.wait_recorder_ready` (``loaded`` + ``armed`` of this pid within 20 s, else
  "recorder missing (Steam relaunch?)"), :meth:`~GameProcess.relaunch`, and the read-only precondition checks
  :meth:`~GameProcess.steam_running` / :meth:`~GameProcess.game_pids` (one ``ps`` call each).
* :class:`RecorderLog` tails ``<dir>/recorder.log`` from the offset it had at launch (the recorder appends: the file
  holds every earlier session too) and yields :class:`LogEvent` rows, one per line, typed from the recorder's own
  ``logf`` format strings (``tools/trace/recorder.cpp``; every format string is pinned by ``tests/btv/
  test_process.py``):

  ============== ==================================================================================================
  kind           data
  ============== ==================================================================================================
  loaded         pid, image
  inactive       reason (main image not BTDB-Steam, UUID differs, vtable entry differs, vtable not writable)
  armed          slide, every, zlevel, allow_online (bool), dir
  ring_armed     name, slots, kb
  ring_off       reason (``BTDB_TRACE_RING=off``, invalid name, shm_open / ftruncate / mmap failure)
  ring_file_only index, header_bytes, limit (this match's header does not fit the ring; file channel only)
  match_detected index, local_slot, spectating, online_flag, skip_connection, ghost (bools but local_slot)
  cannot_open    path (recording disabled for this match)
  recording      index, path
  setup          slot, map, side, mode (eGameModes int), mode_name, rules (the NUMBER of rule files: the names are
                 only in the trace's ``setup`` record), towers, powers (counts)
  ended          index, why, ticks (slot0, slot1), net_ticks, ring_commits, ring_overflows
  dormant        reason
  matchmaking    index, file (bool: ring + trace file, else ring only), note: live-armed, the matchmaking build kept
                 the bot's own live online match armed (``live online matchmaking (opt-in)``, input allowed)
  ring_only      index, ring (False: the ring is not recording either): that match has no trace file
  matchmaking_build  honoured (bool: ``BTDB_TRACE_ALLOW_ONLINE=matchmaking`` set), note (the dylib is the
                 ``-DBTDB_MATCHMAKING_MODE=1`` build); a default build that ignored the value logs a ``warning``
  unloaded       net_off_thread (None on the older line without it)
  screen_armed   name, bytes (the screen segment, btv-memscreen); screen_off: reason
  players        slot, names (the two SMatchMetadata names)
  features       names (the enabled ``BTDB_TRACE_FEATURES``), set (False: the default set, the variable unset)
  input_on       name, slots, bytes (the in-process input segment and its main-run-loop drain, design 1g)
  input_drain    main_thread (the first drain tick ran on the AppKit main thread)
  input_window   number, frame / content (x, y, w, h screen points, bottom-left origin), view (class)
  input_cmd      seq, cmd, window (x, y capture-frame points), base (x, y window base points), keycode
  input_err      seq, reason (a refused command: stale, dormant, no window, bad kind, corrupt; or a raising handler)
  input_off      reason (no input segment, or dormant: every further command is refused)
  replay         match_id (the file name stem), bytes, map, p0, p1, room, icon: one downloaded Battles TV replay file
                 (replay-dump, feature ``replay``, docs/live/REPLAY_DUMP_2026-10-29.md)
  replay_saved   path (``<dir>/replays/<id>.btdbreplay``), sha256, meta (False: the .meta.json write failed)
  replay_skip    reason (empty / oversized download, already on disk, a live online match, a write failure)
  replay_armed   dir (where the files go) / replay_off: reason (the hook is not installed)
  harvest_*      btv-headless (feature ``harvest``, docs/live/BTV_HEADLESS_2026-10-29.md): harvest_armed (name, slots,
                 bytes), harvest_off (reason), harvest_drain (main_thread), harvest_list_req (category, filter, page,
                 limit, offset, search), harvest_list (category, filter, page, entries, note), harvest_entry
                 (match_id, map, p0, p1, room, icon, mode, state, live, dur_s, views, likes, created_ms),
                 harvest_fetch_req / harvest_fetch_done (match_id, bytes, nk_error, listed, note), harvest_refused
                 (seq, reason), harvest_note (seq, text: busy / not ready), harvest_timeout (what, seconds),
                 harvest_ignored / harvest_error (text)
  hide           mode (``none`` / ``policy`` / ``hide`` / ``offscreen`` / ``invisible``), ok (``applied``: True,
                 ``failed``: False), note: the hidden game window (btv-hide, ``BTDB_HIDE``; a later ``re-applied N``
                 line when the game showed / moved its window again); offscreen / invisible also the window state
                 the note carries (:func:`_hide_window`: level, level_name, frame, on_screen, off_screen, visible,
                 occlusion, occlusion_visible); hide_pump: on (bool), note (the dylib calls the game's HTTP manager
                 itself while the hidden window's frame is stalled, harvest only); hide_warning: mode, note
                 (``policy``: this game quits when its window is ordered out)
  ui_*           the UI-tree segment (feature ``ui``): ui_armed (name, bytes, slots, widgets, image (lo, hi)), ui_off
                 (reason: off, invalid name, shm / mmap / RTTI failure), ui_geometry (ok, method: ``ivars`` /
                 ``reshape formula`` / ``frames only`` / None, note), ui_overlay (hooked False, note: no overlay
                 flag), ui_selfcheck / ui_walk (text: the self-check rows, the periodic walk stats), ui_warning (text:
                 ``ui tree:`` no top screen / no buttons, other ``ui:`` problems)
  warning        text (zlib failure, net ticks off the game thread, a skipped hook, an unknown feature name)
  other          text (a line no pattern knows; never raised on)
  ============== ==================================================================================================
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

#: the recorder's eGameModes names, index = ``setup ... mode=`` (``recorder.cpp`` ``trace_path`` kModes)
GAME_MODES = ("Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox")
#: basenames of the Steam client process on macOS (``Steam.AppBundle/Steam/Contents/MacOS/steam_osx``)
STEAM_PROCESS_NAMES = ("steam_osx", "steam")
#: basename of the game binary (``BTDB-Steam.app/Contents/MacOS/BTDB-Steam``)
GAME_PROCESS_NAME = "BTDB-Steam"
#: the reason :meth:`GameProcess.wait_recorder_ready` gives when no ``loaded`` + ``armed`` pair arrives in time
RECORDER_MISSING = "recorder missing (Steam relaunch?)"
#: the Battles TV launch postures (``BTDB_TRACE_FEATURES``, design 1g): dry runs navigate and record nothing,
#: armed runs record too; both deliver input inside the game process
DRY_FEATURES = "screen,input"
ARMED_FEATURES = "trace,ring,screen,input"
#: ``tools/trace/launch_traced.py`` (this file is ``bloonsim/btv/process.py``)
LAUNCHER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                             "tools", "trace", "launch_traced.py")


class LaunchError(RuntimeError):
    """The game cannot be launched (binary missing, recorder not built); the message is what the CLI prints."""


# ---------------------------------------------------------------------------------------------------------------
# recorder.log


@dataclass(frozen=True)
class LogEvent:
    """One ``recorder.log`` line: ``kind`` (module docstring table), ``time`` (the line's ``YYYY-mm-dd HH:MM:SS``,
    "" when the line has no stamp), ``data`` (typed fields) and the raw ``line``."""

    kind: str
    time: str
    data: dict = field(default_factory=dict)
    line: str = ""

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    @property
    def when(self) -> _dt.datetime | None:
        try:
            return _dt.datetime.strptime(self.time, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


_STAMP = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] (.*)$")
_LOADED = re.compile(r"^recorder loaded into pid (\d+) image (.*)$")
_ARMED = re.compile(r"^hooks armed: slide=(\S+) every=(\d+) zlevel=(\d+) allow_online=(\d+) dir=(.*)$")
_RING_ARMED = re.compile(r"^ring (\S+) armed \((\d+) x (\d+) KiB\)$")
_RING_FILE_ONLY = re.compile(r"^ring: header of match (\d+) is (\d+) bytes \(> (\d+)\): this match is recorded to "
                             r"the file only$")
_DETECTED = re.compile(r"^match (\d+) detected: local_slot=(-?\d+) spectating=(\d+) online_flag=(\d+) "
                       r"skip_connection=(\d+) ghost=(\d+)$")
_CANNOT_OPEN = re.compile(r"^cannot open (.*): recording disabled for this match$")
_RECORDING = re.compile(r"^recording match (\d+) to (.*)$")
_SETUP = re.compile(r"^setup slot (\d+): map=(.*?) side=(-?\d+) mode=(-?\d+) rules=(\d+) towers=(\d+) powers=(\d+)$")
_ENDED = re.compile(r"^match (\d+) ended \((.*)\): ticks slot0=(\d+) slot1=(\d+) net_ticks=(\d+) ring_commits=(\d+) "
                    r"ring_overflows=(\d+)$")
_DORMANT = re.compile(r"^DORMANT: (.*?)(?:\. All hooked vtable entries restored.*)?$")
_UNLOADED = re.compile(r"^recorder unloaded(?: \(net ticks off the game thread: (\d+)\))?$")
_WARNINGS = ("zlib compress failed", "net tick handled off the game thread", "features: unknown name",
             "BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored")
#: live-armed: the matchmaking build (recorder.cpp recorder_init / begin_match)
_MM_BUILD = re.compile(r"^matchmaking build \(BTDB_MATCHMAKING_MODE=1\): (.*)$")
_MM_MATCH = re.compile(r"^match (\d+): live online matchmaking \(opt-in\): armed, input allowed, (.*)$")
_RING_ONLY = re.compile(r"^match (\d+) recorded to the ring only \(no trace file\)(.*)$")
_HOOK_SKIPPED = re.compile(r"^(?:net-tick )?vtable entry .* hook (?:\d+ )?skipped$")
#: the screen-state segment (btv-memscreen): ``screen <name> armed (DrawView hook, <n> bytes)`` / ``... screen
#: segment off`` / ``... screen hook skipped|off`` (kind ``screen_off``), and the ``players`` record's names (``players slot N: 'a' vs 'b'``)
_SCREEN_ARMED = re.compile(r"^screen (\S+) armed \(DrawView hook, (\d+) bytes\)$")
_PLAYERS = re.compile(r"^players slot (\d+): '(.*)' vs '(.*)'$")
#: v8 (data-ingest2): the arena room of the same players record (``room slot N: 'name' crc 0x.. icon 'icon'``)
_ROOM = re.compile(r"^room slot (\d+): '(.*)' crc (0x[0-9a-fA-F]+|0) icon '(.*)'$")
#: btv-inproc: the feature set and the in-process input segment / drain (design 1g)
_FEATURES = re.compile(r"^features (\S+) \(BTDB_TRACE_FEATURES (\S+)\)$")
_INPUT_ON = re.compile(r"^input (\S+) armed \((\d+)-slot command ring, (\d+) bytes, .*\)$")
_INPUT_DRAIN = re.compile(r"^input drain running: main_thread=(\d+)$")
_INPUT_WINDOW = re.compile(r"^input window (-?\d+): frame \((.*?)\) content \((.*?)\) view (\S*)$")
_INPUT_ERR = re.compile(r"^input (\d+)(?: refused: (.*)|: the (\S+) handler raised)$")
_INPUT_CMD = re.compile(r"^input (\d+) (\S+): window point \((\S+), (\S+)\) base \((\S+), (\S+)\) key (\d+)$")
#: replay-dump: the Battles TV replay file the client downloaded (recorder.cpp on_replay)
_REPLAY = re.compile(r"^replay (\S+) bytes=(\d+) map=(.*?) players='(.*)' vs '(.*)' room='(.*)' icon='(.*)'$")
_REPLAY_SAVED = re.compile(r"^replay saved (.+) sha256=(\S+?)( \(no meta file: errno -?\d+\))?$")
_REPLAY_ARMED = re.compile(r"^replay hook armed \(DownloadedReplay callback\): files to (.*)$")
#: btv-headless: the harvest segment and the answers of the client's own Battles TV requests (recorder.cpp harvest_*)
_HRV_ARMED = re.compile(r"^harvest (\S+) armed \((\d+)-slot command ring, (\d+) bytes, .*\)$")
_HRV_DRAIN = re.compile(r"^harvest drain running: main_thread=(\d+)$")
_HRV_LIST_REQ = re.compile(r"^harvest list (\S+)/(\S+) page (\d+) requested \(limit (\d+), offset (\d+), "
                           r"search '(.*)'\)$")
_HRV_LIST = re.compile(r"^harvest list (\S+)/(\S+) page (\d+): (\d+) entries(.*)$")
_HRV_ENTRY = re.compile(r"^harvest entry (\S+) map=(\S*) players='(.*?)' vs '(.*?)' room='(.*?)' icon='(.*?)' "
                        r"mode='(.*?)' state=(\S+) live=(\d+) dur=(\d+) views=(\d+) likes=(\d+) created=(\d+)$")
_HRV_FETCH_REQ = re.compile(r"^harvest fetch (\S+) requested$")
_HRV_FETCH_DONE = re.compile(r"^harvest fetch (\S+) done: bytes=(\d+) nk_error=(\d+) listed=(\d+)(.*)$")
_HRV_REFUSED = re.compile(r"^harvest (\d+) refused: (.*)$")
_HRV_NOTE = re.compile(r"^harvest (\d+): (.*)$")
_HRV_TIMEOUT = re.compile(r"^harvest (.*) timed out after (\d+) s \(no answer\)$")
#: btv-hide: the hidden game window (BTDB_HIDE) and its network pump (recorder.cpp hide_*)
_HIDE_PUMP = re.compile(r"^hide pump (on|off): (.*)$")
_HIDE = re.compile(r"^hide (\S+): (applied|failed) \((.*)\)$")
_HIDE_WARN = re.compile(r"^hide (\S+): warning \((.*)\)$")
#: the window state in an offscreen / invisible note (recorder.cpp hide_apply / hide_is_off)
_HIDE_LEVEL = re.compile(r"\blevel (-?\d+) \(([^)]*)\)")
_HIDE_FRAME = re.compile(r"\bframe \((-?[\d.]+), (-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\)")
_HIDE_ON_SCREEN = re.compile(r"\bon screen (\d+)x(\d+) px \(([^)]*)\)")
_HIDE_VISIBLE = re.compile(r"\bvisible=(\d)")
_HIDE_OCCLUSION = re.compile(r"\bocclusion (0x[0-9a-fA-F]+|0) \(visible bit (\d)\)")
_HIDE_WINDOW_MODES = ("offscreen", "invisible")
#: ui-tree: the UI-tree segment, its window geometry, the overlay hook and the self-check / walk stats (recorder.cpp ui_*)
_UI_ARMED = re.compile(r"^ui (\S+) armed \((\d+) bytes: (\d+) slots x (\d+) widgets, image (\S+)-(\S+)\)$")
_UI_GEO_METHOD = re.compile(r"^ui geometry \(([^)]*)\): (.*)$")


def _hide_window(note: str) -> dict[str, Any]:
    """The window state of an ``offscreen`` / ``invisible`` note: level (int) + level_name, frame (x, y, w, h),
    on_screen (w, h) + off_screen (the part is a sliver or nothing), visible (bool), occlusion (int) +
    occlusion_visible (bool: NSWindowOcclusionStateVisible); only the keys the note has."""
    out: dict[str, Any] = {}
    if m := _HIDE_LEVEL.search(note):
        out["level"], out["level_name"] = int(m.group(1)), m.group(2)
    if m := _HIDE_FRAME.search(note):
        out["frame"] = tuple(float(m.group(i)) for i in range(1, 5))
    if m := _HIDE_ON_SCREEN.search(note):
        out["on_screen"] = (int(m.group(1)), int(m.group(2)))
        out["off_screen"] = m.group(3) in ("sliver", "none")
    if m := _HIDE_VISIBLE.search(note):
        out["visible"] = m.group(1) == "1"
    if m := _HIDE_OCCLUSION.search(note):
        out["occlusion"] = int(m.group(1), 16)
        out["occlusion_visible"] = m.group(2) == "1"
    return out


def _floats(s: str) -> tuple[float, ...]:
    try:
        return tuple(float(v) for v in s.split(","))
    except ValueError:
        return ()


def parse_line(line: str) -> LogEvent | None:
    """One ``recorder.log`` line as a :class:`LogEvent`; ``None`` for a blank line. Never raises: an unknown line is
    ``kind="other"``."""
    raw = line.rstrip("\r\n")
    if not raw.strip():
        return None
    m = _STAMP.match(raw)
    ts, text = (m.group(1), m.group(2)) if m else ("", raw)
    text = text.rstrip()

    def ev(kind: str, **data: Any) -> LogEvent:
        return LogEvent(kind, ts, data, raw)

    if m := _LOADED.match(text):
        return ev("loaded", pid=int(m.group(1)), image=m.group(2))
    if "recorder inactive" in text:
        return ev("inactive", reason=text)
    if m := _ARMED.match(text):
        try:
            slide = int(m.group(1), 0)
        except ValueError:
            slide = None
        return ev("armed", slide=slide, every=int(m.group(2)), zlevel=int(m.group(3)),
                  allow_online=m.group(4) != "0", dir=m.group(5))
    if m := _RING_FILE_ONLY.match(text):
        return ev("ring_file_only", index=int(m.group(1)), header_bytes=int(m.group(2)), limit=int(m.group(3)))
    if m := _RING_ARMED.match(text):
        return ev("ring_armed", name=m.group(1), slots=int(m.group(2)), kb=int(m.group(3)))
    if text.startswith("ring") and "file channel only" in text:
        return ev("ring_off", reason=text)
    if m := _DETECTED.match(text):
        return ev("match_detected", index=int(m.group(1)), local_slot=int(m.group(2)), spectating=m.group(3) != "0",
                  online_flag=m.group(4) != "0", skip_connection=m.group(5) != "0", ghost=m.group(6) != "0")
    if m := _MM_MATCH.match(text):
        return ev("matchmaking", index=int(m.group(1)), file=m.group(2).startswith("ring + trace file"), note=m.group(2))
    if m := _RING_ONLY.match(text):
        return ev("ring_only", index=int(m.group(1)), ring=not m.group(2))
    if m := _MM_BUILD.match(text):
        return ev("matchmaking_build", honoured="honoured" in m.group(1), note=m.group(1))
    if m := _CANNOT_OPEN.match(text):
        return ev("cannot_open", path=m.group(1))
    if m := _RECORDING.match(text):
        return ev("recording", index=int(m.group(1)), path=m.group(2))
    if m := _SETUP.match(text):
        mode = int(m.group(4))
        return ev("setup", slot=int(m.group(1)), map=m.group(2), side=int(m.group(3)), mode=mode,
                  mode_name=GAME_MODES[mode] if 0 <= mode < len(GAME_MODES) else "unknown",
                  rules=int(m.group(5)), towers=int(m.group(6)), powers=int(m.group(7)))
    if m := _ENDED.match(text):
        return ev("ended", index=int(m.group(1)), why=m.group(2), ticks=(int(m.group(3)), int(m.group(4))),
                  net_ticks=int(m.group(5)), ring_commits=int(m.group(6)), ring_overflows=int(m.group(7)))
    if m := _DORMANT.match(text):
        return ev("dormant", reason=m.group(1))
    if m := _UNLOADED.match(text):
        return ev("unloaded", net_off_thread=int(m.group(1)) if m.group(1) else None)
    if m := _SCREEN_ARMED.match(text):
        return ev("screen_armed", name=m.group(1), bytes=int(m.group(2)))
    if (text.startswith("screen") and "screen segment off" in text) or text.endswith(("screen hook skipped",
                                                                                      "screen hook off")):
        return ev("screen_off", reason=text)
    if m := _PLAYERS.match(text):
        return ev("players", slot=int(m.group(1)), names=(m.group(2), m.group(3)))
    if m := _ROOM.match(text):
        return ev("room", slot=int(m.group(1)), name=m.group(2), crc=int(m.group(3), 16), icon=m.group(4))
    if m := _FEATURES.match(text):
        return ev("features", names=tuple(n for n in m.group(1).split(",") if n and n != "none"),
                  set=m.group(2) == "set")
    if text.startswith("input"):
        if m := _INPUT_ON.match(text):
            return ev("input_on", name=m.group(1), slots=int(m.group(2)), bytes=int(m.group(3)))
        if m := _INPUT_DRAIN.match(text):
            return ev("input_drain", main_thread=m.group(1) != "0")
        if m := _INPUT_WINDOW.match(text):
            return ev("input_window", number=int(m.group(1)), frame=_floats(m.group(2)),
                      content=_floats(m.group(3)), view=m.group(4))
        if m := _INPUT_ERR.match(text):
            why = m.group(2) if m.group(2) is not None else f"the {m.group(3)} handler raised"
            return ev("input_err", seq=int(m.group(1)), reason=why)
        if m := _INPUT_CMD.match(text):
            try:
                pts = tuple(float(m.group(k)) for k in (3, 4, 5, 6))
            except ValueError:
                pts = ()
            return ev("input_cmd", seq=int(m.group(1)), cmd=m.group(2), window=pts[:2], base=pts[2:],
                      keycode=int(m.group(7)))
        if "input segment off" in text or text.startswith("input off:"):
            return ev("input_off", reason=text)
    if text.startswith("replay "):
        if m := _REPLAY.match(text):
            return ev("replay", match_id=m.group(1), bytes=int(m.group(2)), map=m.group(3), p0=m.group(4),
                      p1=m.group(5), room=m.group(6), icon=m.group(7))
        if m := _REPLAY_SAVED.match(text):
            return ev("replay_saved", path=m.group(1), sha256=m.group(2), meta=m.group(3) is None)
        if text.startswith("replay skipped: "):
            return ev("replay_skip", reason=text[len("replay skipped: "):])
        if m := _REPLAY_ARMED.match(text):
            return ev("replay_armed", dir=m.group(1))
        if text.startswith("replay hook off: "):
            return ev("replay_off", reason=text[len("replay hook off: "):])
    if text.startswith("harvest "):
        if m := _HRV_ENTRY.match(text):
            return ev("harvest_entry", match_id=m.group(1), map=m.group(2), p0=m.group(3), p1=m.group(4),
                      room=m.group(5), icon=m.group(6), mode=m.group(7), state=m.group(8), live=m.group(9) != "0",
                      dur_s=int(m.group(10)), views=int(m.group(11)), likes=int(m.group(12)),
                      created_ms=int(m.group(13)))
        if m := _HRV_LIST_REQ.match(text):
            return ev("harvest_list_req", category=m.group(1), filter=m.group(2), page=int(m.group(3)),
                      limit=int(m.group(4)), offset=int(m.group(5)), search=m.group(6))
        if m := _HRV_LIST.match(text):
            return ev("harvest_list", category=m.group(1), filter=m.group(2), page=int(m.group(3)),
                      entries=int(m.group(4)), note=m.group(5).strip())
        if m := _HRV_FETCH_REQ.match(text):
            return ev("harvest_fetch_req", match_id=m.group(1))
        if m := _HRV_FETCH_DONE.match(text):
            return ev("harvest_fetch_done", match_id=m.group(1), bytes=int(m.group(2)), nk_error=m.group(3) != "0",
                      listed=m.group(4) != "0", note=m.group(5).strip())
        if m := _HRV_ARMED.match(text):
            return ev("harvest_armed", name=m.group(1), slots=int(m.group(2)), bytes=int(m.group(3)))
        if m := _HRV_DRAIN.match(text):
            return ev("harvest_drain", main_thread=m.group(1) != "0")
        if m := _HRV_TIMEOUT.match(text):
            return ev("harvest_timeout", what=m.group(1), seconds=int(m.group(2)))
        if m := _HRV_REFUSED.match(text):
            return ev("harvest_refused", seq=int(m.group(1)), reason=m.group(2))
        if "exception" in text:
            return ev("harvest_error", text=text)
        if "harvest segment off" in text or text.startswith("harvest off:"):
            return ev("harvest_off", reason=text)
        if "answer ignored" in text:
            return ev("harvest_ignored", text=text)
        if m := _HRV_NOTE.match(text):
            return ev("harvest_note", seq=int(m.group(1)), text=m.group(2))
    if text.startswith("hide "):
        if m := _HIDE_PUMP.match(text):
            return ev("hide_pump", on=m.group(1) == "on", note=m.group(2))
        if m := _HIDE.match(text):
            extra = _hide_window(m.group(3)) if m.group(1) in _HIDE_WINDOW_MODES else {}
            return ev("hide", mode=m.group(1), ok=m.group(2) == "applied", note=m.group(3), **extra)
        if m := _HIDE_WARN.match(text):
            return ev("hide_warning", mode=m.group(1), note=m.group(2))
    if text.startswith(("ui ", "ui:")):
        if m := _UI_ARMED.match(text):
            return ev("ui_armed", name=m.group(1), bytes=int(m.group(2)), slots=int(m.group(3)),
                      widgets=int(m.group(4)), image=(m.group(5), m.group(6)))
        if "ui segment off" in text or text.startswith("ui segment name "):
            return ev("ui_off", reason=text)
        if text.startswith("ui geometry unavailable: "):
            return ev("ui_geometry", ok=False, method=None, note=text[len("ui geometry unavailable: "):])
        if m := _UI_GEO_METHOD.match(text):
            return ev("ui_geometry", ok=True, method=m.group(1), note=m.group(2))
        if text.startswith("ui geometry: "):
            return ev("ui_geometry", ok=True, method=None, note=text[len("ui geometry: "):])
        if "overlay callback" in text:
            return ev("ui_overlay", hooked=False, note=text.split(": ", 1)[-1])
        if text.startswith("ui self-check: "):
            return ev("ui_selfcheck", text=text[len("ui self-check: "):])
        if text.startswith("ui walk: "):
            return ev("ui_walk", text=text[len("ui walk: "):])
        if text.startswith(("ui tree: ", "ui: ")):
            return ev("ui_warning", text=text.split(": ", 1)[1])
    if any(w in text for w in _WARNINGS) or _HOOK_SKIPPED.match(text):
        return ev("warning", text=text)
    return ev("other", text=text)


def parse_log(text: str) -> list[LogEvent]:
    """Every event of a whole ``recorder.log`` text, in order. Lines end at ``\\n`` only (as :meth:`RecorderLog.poll`
    splits them): ``str.splitlines`` would also break a line at U+0085 / U+2028 inside a player name (the 2026-10-30
    18:45 harvest entry DUDOMPH)."""
    return [e for e in (parse_line(ln) for ln in text.split("\n")) if e is not None]


class RecorderLog:
    """Tailer over ``<dir>/recorder.log``: :meth:`poll` returns the events of the complete lines written since the
    last poll (a partial last line waits for its newline). Start it with :meth:`at_end` before the launch, so the
    events are this session's only (the recorder opens the file in append mode). A file that shrank (deleted or
    replaced) is read again from the start. A missing file is no events, not an error."""

    def __init__(self, path: str | os.PathLike[str], offset: int = 0):
        self.path = os.fspath(path)
        self.offset = int(offset)
        self.events: list[LogEvent] = []
        self._partial = b""

    @classmethod
    def at_end(cls, path: str | os.PathLike[str]) -> "RecorderLog":
        """A tailer that skips everything the file holds now."""
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        return cls(path, size)

    def poll(self) -> list[LogEvent]:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.offset:
            self.offset, self._partial = 0, b""
        if size == self.offset:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            chunk = f.read()
        self.offset += len(chunk)
        buf = self._partial + chunk
        *lines, self._partial = buf.split(b"\n")
        out = [e for e in (parse_line(b.decode("utf-8", "replace")) for b in lines) if e is not None]
        self.events.extend(out)
        return out

    def of_kind(self, *kinds: str) -> list[LogEvent]:
        """Every event seen so far whose kind is one of ``kinds``."""
        return [e for e in self.events if e.kind in kinds]

    def last(self, kind: str) -> LogEvent | None:
        for e in reversed(self.events):
            if e.kind == kind:
                return e
        return None

    def wait_for(self, kinds: Iterable[str], timeout_s: float, poll_s: float = 0.25,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> LogEvent | None:
        """Poll until an event of one of ``kinds`` arrives (returned) or ``timeout_s`` passes (``None``)."""
        want = set(kinds)
        deadline = clock() + timeout_s
        while True:
            for e in self.poll():
                if e.kind in want:
                    return e
            if clock() >= deadline:
                return None
            sleep(poll_s)


# ---------------------------------------------------------------------------------------------------------------
# processes (read-only; one ps call)


def list_processes(ps_text: str | None = None) -> list[tuple[int, str]]:
    """``(pid, executable path)`` of every process, from one ``ps -axo pid=,comm=`` (or the given text, tests)."""
    if ps_text is None:
        ps_text = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=False).stdout
    out = []
    for ln in ps_text.splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            out.append((int(parts[0]), parts[1].strip()))
    return out


def _basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


@dataclass(frozen=True)
class ReadyResult:
    """:meth:`GameProcess.wait_recorder_ready`: ``ok``, and the reason when not (for the session log / report)."""

    ok: bool
    reason: str = ""
    loaded: LogEvent | None = None
    armed: LogEvent | None = None

    def __bool__(self) -> bool:
        return self.ok


class GameProcess:
    """A launched game. ``popen`` is the ``subprocess.Popen`` (or anything with ``pid``, ``poll``, ``wait``,
    ``send_signal``, ``kill``); ``log`` the :class:`RecorderLog` started before the launch (``None`` without the
    recorder); ``launch_kwargs`` what :meth:`relaunch` passes to :func:`launch` again."""

    def __init__(self, popen: Any, *, dir: str | None = None, recorder: bool = True, ring: str | None = None,
                 log: RecorderLog | None = None, launch_kwargs: dict | None = None,
                 clock: Callable[[], float] = time.monotonic, features: str | None = None):
        self.popen = popen
        self.pid: int = popen.pid
        self.dir = dir
        self.recorder = recorder
        self.ring = ring
        #: ``BTDB_TRACE_FEATURES`` of this launch (None = the recorder's default, or no recorder)
        self.features = features
        self.log = log
        self.launch_kwargs = dict(launch_kwargs or {})
        self.started = clock()
        self._clock = clock
        self.quit_requested = False
        #: how :meth:`quit` ended the process: "term", "kill", or "already_exited"; None before any quit
        self.quit_how: str | None = None

    # -- liveness
    def alive(self) -> bool:
        return self.popen.poll() is None

    @property
    def returncode(self) -> int | None:
        return self.popen.poll()

    def status(self) -> str:
        """``running``; ``quit`` (it exited after :meth:`quit` was asked); ``crashed`` (it exited on its own: a crash,
        the user closing it, or Steam relaunching it without the dylib)."""
        if self.alive():
            return "running"
        return "quit" if self.quit_requested else "crashed"

    def crashed(self) -> bool:
        return self.status() == "crashed"

    def wait(self, timeout: float | None = None) -> int:
        return self.popen.wait(timeout=timeout)

    # -- quit
    def quit(self, grace_s: float = 10.0) -> str:
        """SIGTERM, then SIGKILL when the process is still there after ``grace_s``. Returns (and keeps in
        ``quit_how``) ``term`` / ``kill``, or ``already_exited`` when it had gone before (an exit before the quit stays
        ``crashed`` in :meth:`status`). Idempotent."""
        if self.quit_how is not None:
            return self.quit_how
        if not self.alive():
            self.quit_how = "already_exited"
            return self.quit_how
        self.quit_requested = True
        try:
            self.popen.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.popen.wait(timeout=grace_s)
            self.quit_how = "term"
        except subprocess.TimeoutExpired:
            try:
                self.popen.kill()
            except ProcessLookupError:
                pass
            self.popen.wait(timeout=max(5.0, grace_s))
            self.quit_how = "kill"
        return self.quit_how

    # -- recorder
    def wait_recorder_ready(self, timeout_s: float = 20.0, poll_s: float = 0.25,
                            sleep: Callable[[float], None] = time.sleep) -> ReadyResult:
        """Wait for this pid's ``recorder loaded`` + ``hooks armed`` lines (design 1a: 20 s after the launch). Not ok
        when the game exits first, when the recorder logs ``recorder inactive`` (wrong build), or on the timeout:
        :data:`RECORDER_MISSING` (Steam relaunched the game itself, so the dylib is missing; ``RUNBOOK.md:106-109``).
        The caller quits the game on a failure."""
        if not self.recorder or self.log is None:
            return ReadyResult(False, "launched without the recorder")
        loaded = armed = None
        deadline = self.started + timeout_s
        while True:
            for e in self.log.poll():
                if e.kind == "loaded":
                    loaded = e if e["pid"] == self.pid else loaded
                elif loaded is not None and e.kind == "inactive":
                    return ReadyResult(False, f"recorder inactive: {e['reason']}", loaded)
                elif loaded is not None and e.kind == "armed":
                    armed = e
                    return ReadyResult(True, "", loaded, armed)
            if not self.alive():
                return ReadyResult(False, f"game exited during startup (code {self.returncode}); "
                                          f"{RECORDER_MISSING if loaded is None else 'recorder loaded, not armed'}",
                                   loaded)
            if self._clock() >= deadline:
                why = RECORDER_MISSING if loaded is None else "recorder loaded but hooks not armed"
                return ReadyResult(False, why, loaded)
            sleep(poll_s)

    # -- relaunch
    def relaunch(self) -> "GameProcess":
        """A new :func:`launch` with the same arguments (after a crash; the recorder opens a fresh log and ring)."""
        return launch(**self.launch_kwargs)

    # -- read-only preconditions
    @staticmethod
    def steam_running(ps_text: str | None = None) -> bool:
        """Is the Steam client running (one ``ps``)? Without it the Steam API does not initialise."""
        return any(_basename(p).lower() in STEAM_PROCESS_NAMES for _, p in list_processes(ps_text))

    @staticmethod
    def game_pids(ps_text: str | None = None) -> list[int]:
        """Pids of every running ``BTDB-Steam`` (one game at a time, ``RUNBOOK.md:357``)."""
        return [pid for pid, p in list_processes(ps_text) if _basename(p) == GAME_PROCESS_NAME]

    def __repr__(self) -> str:
        return f"GameProcess(pid={self.pid}, status={self.status()}, recorder={self.recorder})"


def preconditions(recorder: bool = True, *, stop_file: str | None = None, ps_text: str | None = None,
                  features: str | None = None) -> list[str]:
    """The read-only launch checks of design 1a that need no screen access, as a list of problems (empty = go):
    the game binary exists, the dylib is built (``recorder=True`` or any ``features``: every Battles TV posture loads
    it), Steam runs, no other ``BTDB-Steam`` runs, the stop file is absent. No Accessibility permission is needed
    (input is delivered inside the game process, design 1g); Screen Recording (the window capture) is the session's
    check (the former ``python -m bloonsim.screen doctor``, archived in ``archive/screen_perception/``)."""
    lt = launcher()
    problems = []
    if not os.path.exists(lt.app_bin()):
        problems.append(f"game binary not found: {lt.app_bin()}")
    if (recorder or features) and not os.path.exists(lt.dylib_path()):
        problems.append(f"recorder not built: run tools/trace/build.py ({lt.dylib_path()} missing)")
    if ps_text is None:
        ps_text = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=False).stdout
    if not GameProcess.steam_running(ps_text):
        problems.append("Steam is not running")
    others = GameProcess.game_pids(ps_text)
    if others:
        problems.append(f"another BTDB-Steam is running (pid {', '.join(map(str, others))})")
    if stop_file and os.path.exists(stop_file):
        problems.append(f"stop file present: {stop_file}")
    return problems


# ---------------------------------------------------------------------------------------------------------------
# launch (tools/trace/launch_traced.py holds the code; loaded by path, once)

_LAUNCHER = None


def launcher():
    """The ``tools/trace/launch_traced.py`` module."""
    global _LAUNCHER
    if _LAUNCHER is None:
        spec = importlib.util.spec_from_file_location("_btv_launch_traced", LAUNCHER_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LAUNCHER = mod
    return _LAUNCHER


def launch(dir: str | None = None, every: int = 1, ring: str | None = None, recorder: bool = True,
           **kw: Any) -> GameProcess:
    """``launch_traced.launch``: ``dir`` defaults to the launcher's ``DEFAULT_DIR`` (``$BLOONSIM_TRACES`` or the
    repo's ``game_data/traces``), ``ring`` to ``btdb_live``. The three postures: ``recorder=True`` (the recorder's
    default features, ``trace,ring,screen``), ``recorder=False`` (no dylib at all, ``BTDB_TRACE_DISABLE=1``) and
    ``recorder=True, features="..."`` (the Battles TV postures ``screen,input`` / ``trace,ring,screen,input``,
    :data:`DRY_FEATURES` / :data:`ARMED_FEATURES`). Raises :class:`LaunchError` (binary / dylib missing) or
    ``ValueError`` (bad ring name or feature list)."""
    lt = launcher()
    return lt.launch(lt.DEFAULT_DIR if dir is None else dir, every, lt.DEFAULT_RING if ring is None else ring,
                     recorder, **kw)
