"""Headless Battles TV harvest (branch btv-headless, user decision 2026-10-29; ``docs/live/BTV_HEADLESS_2026-10-29.md``).

The game is launched once and stays at its main menu; nothing is clicked and nothing is captured from the screen.
The recorder dylib (``tools/trace/recorder.cpp``, feature ``harvest`` next to ``replay``) calls two of the client's
own request functions on the app's own ``Replays::CReplayManager``, on the game's main thread, for commands this
module writes into a 4 KiB POSIX shared-memory segment (default ``/btdb_harvest``, ``BTDB_TRACE_HARVEST``):

* ``list(category, filter, search, page)`` -> ``CReplayManager::SearchReplays`` with the filter the replay select
  screen would build (``CReplaySelectScreen::UpdateFilter``); the answer is logged to ``recorder.log`` as
  ``harvest list <Category>/<Filter> page N: K entries`` followed by one ``harvest entry <id> map=.. players='..' vs
  '..' room='..' icon='..' mode='..' state=.. live=0|1 dur=<s> views=.. likes=.. created=<ms>`` line per match;
* ``fetch(match_id)`` -> ``CReplayManager::RequestReplayData``; the downloaded file is written by the replay writer
  (``replay <id> bytes=..`` + ``replay saved <path> sha256=..``, ``<traces>/replays/<id>.btdbreplay`` +
  ``.meta.json``), then ``harvest fetch <id> done: bytes=N nk_error=0|1 listed=0|1``.

The dylib refuses (``result``) a command while dormant / during a live match (``DORMANT``), while a request is
outstanding (``BUSY``), within 5 s of the last request (``TOO_SOON``), before the app / its replay manager / the Battles
TV settings exist (``NOT_READY``), and arguments out of range (``BAD_ARG``). This module paces far slower
(``--pace-s``, default 25 s between fetches).

Segment layout (little endian; ``HrvSeg`` / ``HrvCmd`` in recorder.cpp, whose ``static_assert`` offsets the tests
pin)::

    0    char[8] magic "BTDBHRV1"   8 u32 version (1)   12 u32 size (4096)
    16   u64 cmd_seq      24 u64 done_seq      32 u32 flags (ACTIVE 1, DORMANT 2, MAIN_THREAD 4, BUSY 8)
    36   u32 last_error   40 u64 last_err_seq  48 u64 heartbeat_wall_ns (CLOCK_UPTIME_RAW)
    56   u32 pid          60 u32 n_slots (15)  64 u64 requests  72 u64 answered  80 u64 last_request_wall_ns
    128  15 commands x 256: u64 seq, u32 kind (1 list, 2 fetch), u32 category, u32 filter, u32 page, u32 limit,
         u32 reserved, char[192] text (search text / match id, NUL-terminated), u64 issued_wall_ns,
         16 reserved bytes, u32 result (0xffffffff pending), u32 crc (zlib.crc32 of bytes 0..232)

Command ``n`` lives in slot ``(n - 1) % 15``; written field by field, its ``seq`` last, then ``cmd_seq`` (the drain
reads a slot only once seq and crc match: this process is arm64-native, the game runs under Rosetta).

Launch posture: ``BTDB_TRACE_FEATURES=replay,harvest`` (:data:`HARVEST_FEATURES`). ``screen`` and ``input`` are not
needed: the request path reaches the app through ``NSApp`` -> ``AppDelegate`` -> ``glView`` -> ``m_pAppClass`` itself,
and nothing is clicked. ``replay`` also arms the dormant rule (the ``CGameScreen::Process`` match detector).

Hidden window (btv-hide, ``--hide``, default :data:`DEFAULT_HIDE` = ``invisible``): ``BTDB_HIDE``
(``launch_traced``), the dylib hides the game window (``none`` / ``policy`` / ``hide`` / ``offscreen`` /
``invisible``; ``policy`` makes this game quit, 2026-10-29) and logs ``hide <mode>: applied (...)`` / ``failed
(...)`` (``invisible``: the window level, frame, on-screen part, visible flag and occlusion state, parsed into the
event's ``level`` / ``frame`` / ``on_screen`` / ``visible`` / ``occlusion_visible``); while the hidden window's frame
is stalled it pumps the game's HTTP manager itself
(``hide pump on: ...``), because the client delivers every answer from inside the frame
(``docs/live/BTV_HEADLESS_2026-10-29.md`` "Hidden window"). The session log carries those lines (``recorder`` rows)
and the summary the last ``hide`` line and the pump's on / off count.

Live watch (btv-livewatch, ``--watch-live``, :meth:`Harvester.watch`; the doc's "Live watch" section): a long-running
loop that polls the Live lists, keeps the running pro matches in ``<traces>/replays/pending_live.json`` and fetches
each once it left the list (+ a settle delay), retrying a missing file with growing delays; the other lists are
re-listed every ``every_s``; every request, list or fetch, at least ``pace_s`` after the previous one.
"""

from __future__ import annotations

import json
import mmap
import os
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

DEFAULT_NAME = "btdb_harvest"
HARVEST_FEATURES = "replay,harvest"
#: ``BTDB_HIDE`` modes (``tools/trace/launch_traced.py`` HIDE_MODES = recorder.cpp ``kHideNames``) and the harvest's
#: default: the window stays ordered in (the game quits without it, 2026-10-29) below the desktop picture, off screen
HIDE_MODES = ("none", "policy", "hide", "offscreen", "invisible")
DEFAULT_HIDE = "invisible"
#: the window state ``process.parse_line`` reads from an ``offscreen`` / ``invisible`` ``hide`` line (summary
#: ``hide.window``)
WINDOW_KEYS = ("level", "level_name", "frame", "on_screen", "off_screen", "visible", "occlusion", "occlusion_visible")
MAGIC = b"BTDBHRV1"
VERSION = 1
SIZE = 4096
N_SLOTS = 15
HEADER = 128
CMD_SIZE = 256
TEXT_LEN = 192
STALE_S = 10.0
MIN_GAP_S = 5.0
REQUEST_TIMEOUT_S = 120.0
TORN_TICKS = 20
MAX_LIMIT = 100
MAX_PAGE = 9

FLAG_ACTIVE, FLAG_DORMANT, FLAG_MAIN_THREAD, FLAG_BUSY = 1, 2, 4, 8
LIST, FETCH = 1, 2
KIND_NAMES = {LIST: "list", FETCH: "fetch"}
OK, STALE, DORMANT, NOT_READY, BAD_KIND, CORRUPT, BUSY, TOO_SOON, BAD_ARG, FAILED = range(10)
PENDING = 0xFFFFFFFF
RESULT_NAMES = {OK: "ok", STALE: "stale", DORMANT: "dormant", NOT_READY: "not ready", BAD_KIND: "bad kind",
                CORRUPT: "corrupt", BUSY: "busy", TOO_SOON: "too soon", BAD_ARG: "bad argument", FAILED: "failed"}

#: eReplayCategory / eReplayFilter values (``Replays::sReplayCategory`` / ``sReplayFilter`` string tables) and the
#: names the dylib's log lines use
CATEGORIES = {"live": 1, "trending": 2, "popular": 3, "followed": 4}
CATEGORY_NAMES = {1: "Live", 2: "Trending", 3: "Popular", 4: "Followed"}
FILTERS = {"any": 1, "prestige": 2, "assault": 3, "long": 4}
FILTER_NAMES = {1: "Any", 2: "Prestige", 3: "Assault", 4: "Long"}

OFF_MAGIC, OFF_VERSION, OFF_SIZE, OFF_CMD_SEQ, OFF_DONE_SEQ = 0, 8, 12, 16, 24
OFF_FLAGS, OFF_LAST_ERROR, OFF_LAST_ERR_SEQ, OFF_HEARTBEAT, OFF_PID, OFF_N_SLOTS = 32, 36, 40, 48, 56, 60
OFF_REQUESTS, OFF_ANSWERED, OFF_LAST_REQUEST, OFF_CMDS = 64, 72, 80, 128
C_SEQ, C_KIND, C_CATEGORY, C_FILTER, C_PAGE, C_LIMIT, C_TEXT, C_ISSUED, C_RESULT, C_CRC = (0, 8, 12, 16, 20, 24, 32,
                                                                                          224, 248, 252)
CRC_LEN = 232
SEGMENT_END = OFF_CMDS + N_SLOTS * CMD_SIZE  # 3968 = sizeof(HrvSeg)
assert SEGMENT_END == 3968 and SEGMENT_END <= SIZE

_HEAD = struct.Struct("<8sIIQQIIQQIIQQQ")  # magic .. last_request_wall_ns (88 bytes)
_CMD = struct.Struct(f"<QIIIIII{TEXT_LEN}sQ16sII")
_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
assert _HEAD.size == 88 and _CMD.size == CMD_SIZE

_UPTIME_CLOCK = getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC)


def uptime_ns() -> int:
    """The dylib's clock (``clock_gettime_nsec_np(CLOCK_UPTIME_RAW)``) in ns."""
    return time.clock_gettime_ns(_UPTIME_CLOCK)


class HarvestError(RuntimeError):
    """A harvest command failed (refused, no answer, no segment)."""

    dormant = False


class HarvestRefused(HarvestError):
    def __init__(self, seq: int, result: int, what: str = "") -> None:
        self.seq, self.result = seq, result
        self.dormant = result == DORMANT
        super().__init__(f"harvest command {seq}{' (' + what + ')' if what else ''} refused: "
                         f"{RESULT_NAMES.get(result, str(result))}")


class HarvestTimeout(HarvestError):
    """The drain did not finish the command in time (the game's main loop is not running)."""


@dataclass(frozen=True)
class HarvestHeader:
    magic: bytes
    version: int
    size: int
    cmd_seq: int
    done_seq: int
    flags: int
    last_error: int
    last_err_seq: int
    heartbeat_wall_ns: int
    pid: int
    n_slots: int
    requests: int
    answered: int
    last_request_wall_ns: int

    @property
    def active(self) -> bool:
        return bool(self.flags & FLAG_ACTIVE)

    @property
    def dormant(self) -> bool:
        return bool(self.flags & FLAG_DORMANT)

    @property
    def busy(self) -> bool:
        return bool(self.flags & FLAG_BUSY)

    @property
    def main_thread(self) -> bool:
        return bool(self.flags & FLAG_MAIN_THREAD)

    def age_s(self, now_ns: int | None = None) -> float:
        if not self.heartbeat_wall_ns:
            return float("inf")
        return ((now_ns if now_ns is not None else uptime_ns()) - self.heartbeat_wall_ns) / 1e9


@dataclass(frozen=True)
class Command:
    seq: int
    kind: int
    category: int
    filter: int
    page: int
    limit: int
    text: str
    issued_wall_ns: int
    result: int
    crc: int

    def crc_ok(self, raw: bytes) -> bool:
        return zlib.crc32(raw[:CRC_LEN]) & 0xFFFFFFFF == self.crc


def pack_command(seq: int, kind: int, *, category: int = 0, filter: int = 0, page: int = 0, limit: int = 0,
                 text: str = "", issued_wall_ns: int = 0, result: int = PENDING) -> bytes:
    tb = text.encode("utf-8")
    if len(tb) > TEXT_LEN - 1:
        raise ValueError(f"harvest text {text!r} longer than {TEXT_LEN - 1} bytes")
    body = _CMD.pack(seq, kind, category, filter, page, limit, 0, tb.ljust(TEXT_LEN, b"\0"), issued_wall_ns,
                     b"\0" * 16, result, 0)
    crc = zlib.crc32(body[:CRC_LEN]) & 0xFFFFFFFF
    return body[:C_CRC] + _U32.pack(crc)


def unpack_command(raw: bytes) -> Command:
    seq, kind, cat, filt, page, limit, _r0, text, issued, _r1, result, crc = _CMD.unpack_from(raw, 0)
    return Command(seq, kind, cat, filt, page, limit, text.split(b"\0", 1)[0].decode("utf-8", "replace"), issued,
                   result, crc)


def _shm_open(name: str, flags: int) -> int:
    import _posixshmem  # no resource tracker: attaching never unlinks the game's segment

    return _posixshmem.shm_open("/" + name.lstrip("/"), flags, mode=0o600)


def unlink(name: str) -> bool:
    import _posixshmem

    try:
        _posixshmem.shm_unlink("/" + name.lstrip("/"))
        return True
    except FileNotFoundError:
        return False


class HarvestSeg:
    """This process's side of the segment (:meth:`issue`, :meth:`wait_done`); ``HarvestSeg(buffer)`` works on any
    buffer of the layout (tests), :meth:`attach` maps the dylib's."""

    def __init__(self, buf: Any, *, owner: Any = None, name: str | None = None) -> None:
        self.buf = buf
        self._owner = owner
        self.name = name

    @classmethod
    def attach(cls, name: str = DEFAULT_NAME) -> "HarvestSeg":
        fd = _shm_open(name, os.O_RDWR)
        try:
            m = mmap.mmap(fd, SIZE)
        finally:
            os.close(fd)
        return cls(m, owner=m, name=name)

    def close(self) -> None:
        if self._owner is not None and not self._owner.closed:
            self._owner.close()

    def ready(self) -> bool:
        return bytes(self.buf[OFF_MAGIC:OFF_MAGIC + 8]) == MAGIC

    def header(self) -> HarvestHeader:
        return HarvestHeader(*_HEAD.unpack_from(self.buf, 0))

    def command(self, seq: int) -> Command:
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        return unpack_command(bytes(self.buf[off:off + CMD_SIZE]))

    def issue(self, kind: int, *, category: int = 0, filter: int = 0, page: int = 0, limit: int = 0,
              text: str = "", now_ns: int | None = None) -> int:
        if not self.ready():
            raise HarvestError("harvest segment not initialised (no magic)")
        h = self.header()
        if h.version != VERSION:
            raise HarvestError(f"harvest segment version {h.version} (this module knows {VERSION})")
        if kind not in KIND_NAMES:
            raise ValueError(f"unknown harvest command kind {kind}")
        seq = h.cmd_seq + 1
        if seq - h.done_seq > N_SLOTS:
            raise HarvestTimeout(f"harvest ring full: {h.cmd_seq - h.done_seq} commands unfinished")
        raw = pack_command(seq, kind, category=category, filter=filter, page=page, limit=limit, text=text,
                           issued_wall_ns=uptime_ns() if now_ns is None else now_ns)
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        self.buf[off + 8:off + CMD_SIZE] = raw[8:]  # the fields, then the seq, then cmd_seq
        self.buf[off:off + 8] = raw[:8]
        _U64.pack_into(self.buf, OFF_CMD_SEQ, seq)
        return seq

    def result(self, seq: int) -> int | None:
        (done,) = _U64.unpack_from(self.buf, OFF_DONE_SEQ)
        if done < seq:
            return None
        return self.command(seq).result

    def wait_done(self, seq: int, timeout_s: float = 3.0, *, poll_s: float = 0.05,
                  sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                  what: str = "") -> int:
        """:data:`OK`, else :class:`HarvestRefused`; :class:`HarvestTimeout` after ``timeout_s``."""
        deadline = clock() + timeout_s
        while True:
            r = self.result(seq)
            if r is not None and r != PENDING:
                if r != OK:
                    raise HarvestRefused(seq, r, what)
                return r
            if clock() >= deadline:
                raise HarvestTimeout(f"harvest command {seq}{' (' + what + ')' if what else ''}: no answer from the "
                                     f"game's drain within {timeout_s:.1f} s")
            sleep(poll_s)


class HarvestDrain:
    """Python mirror of recorder.cpp's ``harvest_open`` / ``harvest_tick`` (tests): one command per tick, the same
    refusals in the same order (kind, dormant, stale, text, busy, 5 s gap, then ``execute(cmd) -> result``, the
    dylib's not-ready checks and the request itself). ``answer()`` ends the outstanding request (what the client's
    answer callback does)."""

    def __init__(self, buf: Any | None = None, *, name: str | None = None, pid: int | None = None,
                 execute: Callable[[Command], int] | None = None) -> None:
        self.buf = buf if buf is not None else bytearray(SIZE)
        self.name = name
        self.execute = execute
        self.dormant = False
        self.outstanding = False
        self.last_request_ns = 0
        self._torn = 0
        _HEAD.pack_into(self.buf, 0, b"\0" * 8, VERSION, SIZE, 0, 0, FLAG_ACTIVE, 0, 0, 0,
                        os.getpid() if pid is None else pid, N_SLOTS, 0, 0, 0)
        self.buf[OFF_MAGIC:OFF_MAGIC + 8] = MAGIC

    @classmethod
    def create(cls, name: str, **kw: Any) -> "HarvestDrain":
        unlink(name)
        fd = _shm_open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        try:
            os.ftruncate(fd, SIZE)
            m = mmap.mmap(fd, SIZE)
        except BaseException:
            os.close(fd)
            unlink(name)
            raise
        os.close(fd)
        return cls(m, name=name, **kw)

    def close(self, unlink_segment: bool = True) -> None:
        if isinstance(self.buf, mmap.mmap) and not self.buf.closed:
            self.buf.close()
        if unlink_segment and self.name:
            unlink(self.name)

    def _flags(self, set_: int = 0, clear: int = 0) -> None:
        (f,) = _U32.unpack_from(self.buf, OFF_FLAGS)
        _U32.pack_into(self.buf, OFF_FLAGS, (f & ~clear) | set_)

    def go_dormant(self) -> None:
        self.dormant = True
        self._flags(FLAG_DORMANT)

    def answer(self) -> None:
        self.outstanding = False
        self._flags(0, FLAG_BUSY)
        (n,) = _U64.unpack_from(self.buf, OFF_ANSWERED)
        _U64.pack_into(self.buf, OFF_ANSWERED, n + 1)

    def _complete(self, seq: int, res: int) -> None:
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        _U32.pack_into(self.buf, off + C_RESULT, res)
        if res != OK:
            _U32.pack_into(self.buf, OFF_LAST_ERROR, res)
            _U64.pack_into(self.buf, OFF_LAST_ERR_SEQ, seq)
        _U64.pack_into(self.buf, OFF_DONE_SEQ, seq)

    def tick(self, now_ns: int | None = None, *, main_thread: bool = True) -> int:
        now = uptime_ns() if now_ns is None else now_ns
        _U64.pack_into(self.buf, OFF_HEARTBEAT, now)
        if main_thread:
            self._flags(FLAG_MAIN_THREAD)
        if self.dormant:
            self._flags(FLAG_DORMANT)
        (done,) = _U64.unpack_from(self.buf, OFF_DONE_SEQ)
        (want,) = _U64.unpack_from(self.buf, OFF_CMD_SEQ)
        if want <= done:
            return 0
        seq = done + 1
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        raw = bytes(self.buf[off:off + CMD_SIZE])
        c = unpack_command(raw)
        if c.seq != seq or not c.crc_ok(raw):
            self._torn += 1
            if self._torn < TORN_TICKS:
                return 0
            self._torn = 0
            self._complete(seq, CORRUPT)
            return 1
        self._torn = 0
        res = self._one(c, now) if main_thread else NOT_READY
        self._complete(seq, res)
        return 1

    def _one(self, c: Command, now: int) -> int:
        if c.kind not in KIND_NAMES:
            return BAD_KIND
        if self.dormant:
            return DORMANT
        age = now - c.issued_wall_ns
        if age < -50_000_000 or age > STALE_S * 1e9:
            return STALE
        if self.outstanding:
            return BUSY
        if self.last_request_ns and now - self.last_request_ns < MIN_GAP_S * 1e9:
            return TOO_SOON
        if c.kind == LIST and (not 1 <= c.category <= 4 or c.filter > 4 or c.page > MAX_PAGE):
            return BAD_ARG
        if c.kind == FETCH and not valid_match_id(c.text):
            return BAD_ARG
        res = self.execute(c) if self.execute is not None else OK
        if res == OK:
            self.outstanding = True
            self.last_request_ns = now
            self._flags(FLAG_BUSY)
            for o in (OFF_REQUESTS,):
                (n,) = _U64.unpack_from(self.buf, o)
                _U64.pack_into(self.buf, o, n + 1)
            _U64.pack_into(self.buf, OFF_LAST_REQUEST, now)
        return res


def valid_match_id(s: str) -> bool:
    """``[A-Za-z0-9_-]{1,64}`` (the dylib's fetch argument check)."""
    return 0 < len(s) <= 64 and all(c.isascii() and (c.isalnum() or c in "-_") for c in s)


# ------------------------------------------------------------------------------------------------------------------
# the harvest loop
# ------------------------------------------------------------------------------------------------------------------
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3


def parse_lists(spec: str) -> list[tuple[int, int]]:
    """``"popular,trending/assault,live/any"`` -> [(category, filter)]; a missing filter is Any."""
    out = []
    for part in (p.strip().lower() for p in spec.split(",")):
        if not part:
            continue
        cat, _, filt = part.partition("/")
        if cat not in CATEGORIES:
            raise ValueError(f"unknown category {cat!r} (known: {', '.join(CATEGORIES)})")
        filt = filt or "any"
        if filt not in FILTERS:
            raise ValueError(f"unknown filter {filt!r} (known: {', '.join(FILTERS)})")
        out.append((CATEGORIES[cat], FILTERS[filt]))
    if not out:
        raise ValueError("no list named")
    return out


def on_disk(replays_dir: Path, match_id: str) -> bool:
    """A replay file of this id is already under ``<traces>/replays/`` (``<id>.btdbreplay`` or ``<id>_<sha8>...``)."""
    if (replays_dir / f"{match_id}.btdbreplay").exists():
        return True
    try:
        return any(p.name.startswith(match_id + "_") and p.name.endswith(".btdbreplay")
                   for p in replays_dir.iterdir())
    except OSError:
        return False


def room_ok(entry: dict, words: str) -> bool | None:
    """The entry's room against ``words`` (``session.pro_room``): None when the entry has no room."""
    from bloonsim.btv.session import pro_room

    ok, _ = pro_room({"replay": {"room": entry.get("room", ""), "icon": entry.get("icon", "")}}, words)
    return ok


#: game modes that are never pro data whatever the room says (= ``bloonsim.trace.dataset_tables.NON_PRO_MODES``,
#: pinned by a test): Card Battle and Defense have rooms named after the arenas (``CardBattle_Ceramic``); the
#: entry's ``mode`` is the match's ``match_game_mode_string`` (``Arena`` / ``Assault`` / ``CardBattle`` / ``Defense``)
NON_PRO_MODES = ("CardBattle", "Defense")


def mode_ok(entry: dict) -> bool:
    """False for a Card Battle / Defense entry (its ``mode``, or a room named ``CardBattle_*`` / ``Defense*``)."""
    mode = str(entry.get("mode") or "").lower()
    room = str(entry.get("room") or "").lower()
    return not any(mode == m.lower() or room.startswith(m.lower()) for m in NON_PRO_MODES)


#: the live watch's state file under ``<traces>/replays/`` (``Harvester.watch``)
PENDING_FILE = "pending_live.json"
PENDING_VERSION = 1
#: the fields of a Live entry kept with a pending id
LIVE_FIELDS = ("map", "p0", "p1", "room", "icon", "mode", "created_ms")


@dataclass
class HarvestConfig:
    traces: Path
    lists: list[tuple[int, int]] = field(default_factory=lambda: [(3, 1), (2, 1)])
    search: str = ""
    pages: int = 1
    limit: int = 0  # 0 = the client's uReplayLimit (100)
    pace_s: float = 25.0  # between two fetches (the dylib's floor is 5 s)
    list_pace_s: float = 10.0  # between two list requests
    max_fetches: int | None = None
    dry: bool = False
    rooms: str = ""  # comma words: only entries whose room / icon holds one (no room: kept); "" = every entry
    include_live: bool = False  # running matches have no replay file yet (the client spectates them instead)
    stop_file: Path | None = None
    features: str = HARVEST_FEATURES
    hide: str = DEFAULT_HIDE  # BTDB_HIDE of the launch (HIDE_MODES)
    #: keep the Mac from idle-sleeping while the game runs (``caffeinate -i -w <game pid>``): the 2026-10-30
    #: overnight watch lost 4.4 of 8.5 h to system sleep (docs/live/BTV_HEADLESS_2026-10-29.md section 8f)
    awake: bool = True
    recorder_wait_s: float = 30.0
    armed_wait_s: float = 30.0
    ready_wait_s: float = 240.0  # NOT_READY retried this long (the game loads, logs in, reads the BTV settings)
    list_timeout_s: float = 60.0
    fetch_timeout_s: float = REQUEST_TIMEOUT_S + 10.0
    quit_grace_s: float = 10.0
    poll_s: float = 0.25
    # ---- live watch (``--watch-live``; docs/live/BTV_HEADLESS_2026-10-29.md "Live watch") ----
    watch_live: bool = False
    watch_s: float = 3600.0  # the watch ends (the game is quit) after this long
    live_poll_s: float = 120.0  # Live/Any (+ the live/* lists of ``lists``) every this long
    every_s: float = 900.0  # the other lists of ``lists`` (Popular / Trending change slowly) every this long
    settle_s: float = 90.0  # a pending id is fetched this long after it left the Live list (the server writes the file)
    live_min_s: float = 0.0  # and not before this long after it was first seen (0 = only the settle delay)
    live_retry_s: tuple[float, ...] = (120.0, 300.0, 900.0)  # after a failed attempt (nk_error / 0 bytes); then dropped

    def __post_init__(self) -> None:
        self.traces = Path(os.path.abspath(self.traces))
        self.hide = str(self.hide).strip().lower()
        if self.hide not in HIDE_MODES:
            raise ValueError(f"hide {self.hide!r}: one of {', '.join(HIDE_MODES)}")

    def stop_path(self) -> Path:
        return Path(self.stop_file) if self.stop_file is not None else self.traces / "STOP"

    def pending_path(self) -> Path:
        return self.traces / "replays" / PENDING_FILE

    def live_lists(self) -> list[tuple[int, int]]:
        """The watch's Live lists: Live/Any always, then every ``live/<filter>`` of :attr:`lists`."""
        out = [(CATEGORIES["live"], FILTERS["any"])]
        return out + [lf for lf in self.lists if lf[0] == CATEGORIES["live"] and lf not in out]

    def other_lists(self) -> list[tuple[int, int]]:
        """The watch's slow lists (every :attr:`every_s`): the non-live entries of :attr:`lists`."""
        return [lf for lf in self.lists if lf[0] != CATEGORIES["live"]]


class Stop(Exception):
    """The stop file appeared."""


class Harvester:
    """One session: launch, wait for the dylib, lists, fetches, quit. ``launch() -> proc`` (``pid``, ``alive()``,
    ``quit(grace_s)``, ``log`` = a ``process.RecorderLog``, ``wait_recorder_ready(timeout_s)``), ``attach(name) ->
    HarvestSeg``; ``sleep`` / ``clock`` injectable (tests)."""

    def __init__(self, cfg: HarvestConfig, *, launch: Callable[[], Any], attach: Callable[[str], HarvestSeg],
                 log: Any, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 now_ns: Callable[[], int] = uptime_ns, wall: Callable[[], float] = time.time,
                 keep_awake: Callable[[int], Any] | None = None) -> None:
        self.cfg = cfg
        self._launch = launch
        self._attach = attach
        self._keep_awake = keep_awake  # ``keep_awake(game pid) -> process-like (poll(), terminate()) | None``
        self.awake_proc: Any = None
        self.log = log
        self.sleep = sleep
        self.clock = clock
        self.now_ns = now_ns
        self.wall = wall  # the live watch's pending times (persisted across restarts: wall-clock seconds)
        self.pending: dict[str, dict] = {}
        self._live_skipped: set[str] = set()  # live ids already filtered out (not re-checked every poll)
        self.last_list: dict[str, Any] = {}
        self.proc: Any = None
        self.seg: HarvestSeg | None = None
        self.events: list[Any] = []  # every recorder.log event of this session
        self._seen = 0
        self.entries: dict[str, dict] = {}
        self.fetched: list[dict] = []
        self.last_request = -1e18

    # ---- recorder.log ----
    def pump(self) -> list[Any]:
        new = list(self.proc.log.poll()) if self.proc is not None and self.proc.log is not None else []
        for e in new:
            self.events.append(e)
            if e.kind.startswith("harvest") and e.kind != "harvest_entry" or e.kind in (
                    "replay_saved", "replay_skip", "dormant", "replay_off", "inactive", "hide", "hide_pump",
                    "hide_warning"):
                self.log.row("recorder", event=e.kind, **{k: v for k, v in e.data.items()})
        return new

    def wait_event(self, pred: Callable[[Any], bool], timeout_s: float, *, start: int | None = None) -> Any | None:
        """The first event (from index ``start`` of :attr:`events`) for which ``pred`` holds, polling until
        ``timeout_s``; None on the timeout. Honours the stop file."""
        i = len(self.events) if start is None else start
        deadline = self.clock() + timeout_s
        while True:
            self.pump()
            while i < len(self.events):
                e = self.events[i]
                i += 1
                if pred(e):
                    return e
            if any(e.kind == "dormant" for e in self.events):
                raise HarvestError("the recorder went dormant")
            if self.proc is not None and not self.proc.alive():
                raise HarvestError("the game exited")
            if self.clock() >= deadline:
                return None
            self.check_stop()
            self.sleep(self.cfg.poll_s)

    def check_stop(self) -> None:
        if self.cfg.stop_path().exists():
            raise Stop(f"stop file {self.cfg.stop_path()}")

    # ---- commands ----
    def command(self, kind: int, what: str, **kw: Any) -> None:
        """Issue one command and wait for its result; ``NOT_READY`` is retried until ``ready_wait_s``, ``TOO_SOON``
        and ``BUSY`` until the dylib's request timeout. Raises :class:`HarvestRefused` otherwise."""
        deadline = self.clock() + self.cfg.ready_wait_s
        busy_deadline = self.clock() + REQUEST_TIMEOUT_S + 15.0
        while True:
            self.check_stop()
            seq = self.seg.issue(kind, now_ns=self.now_ns(), **kw)
            try:
                self.seg.wait_done(seq, 3.0, sleep=self.sleep, clock=self.clock, what=what)
                self.last_request = self.clock()
                return
            except HarvestRefused as e:
                self.log.row("refused", what=what, seq=e.seq, result=RESULT_NAMES.get(e.result, e.result))
                if e.result == NOT_READY and self.clock() < deadline:
                    self.sleep(5.0)
                    continue
                if e.result in (TOO_SOON, BUSY) and self.clock() < busy_deadline:
                    self.sleep(2.0)
                    continue
                raise

    def pace(self, gap_s: float) -> None:
        while self.clock() - self.last_request < gap_s:
            self.check_stop()
            self.pump()
            self.sleep(min(1.0, gap_s - (self.clock() - self.last_request)))

    def list_page(self, cat: int, filt: int, page: int) -> list[dict]:
        cname, fname = CATEGORY_NAMES[cat], FILTER_NAMES[filt]
        what = f"list {cname}/{fname} page {page}"
        # the watch counts list requests in the one-request-per-pace_s budget too
        self.pace(max(self.cfg.list_pace_s, self.cfg.pace_s) if self.cfg.watch_live else self.cfg.list_pace_s)
        self.pump()
        start = len(self.events)
        self.last_list = {"ok": False, "entries": 0, "limit": self.cfg.limit or MAX_LIMIT}
        self.command(LIST, what, category=cat, filter=filt, page=page, limit=self.cfg.limit, text=self.cfg.search)

        def is_answer(e: Any) -> bool:
            return (e.kind == "harvest_list" and (e["category"], e["filter"], e["page"]) == (cname, fname, page)) \
                or (e.kind == "harvest_timeout" and e["what"] == what)

        ans = self.wait_event(is_answer, self.cfg.list_timeout_s, start=start)
        if ans is None or ans.kind == "harvest_timeout":
            self.log.row("list_timeout", what=what)
            return []
        n = ans["entries"]
        # by identity from this request on: list.index() compares by value and would find an earlier identical
        # answer line (the same list re-listed with the same count, every poll of the live watch)
        idx = next(i for i in range(start, len(self.events)) if self.events[i] is ans)
        out: list[dict] = []
        deadline = self.clock() + 5.0
        while len(out) < n:  # the entry lines follow the list line (same callback)
            self.pump()
            out = [e.data for e in self.events[idx + 1:] if e.kind == "harvest_entry"][:n]
            if len(out) >= n or self.clock() >= deadline:
                break
            self.sleep(self.cfg.poll_s)
        reqs = [e for e in self.events[start:idx] if e.kind == "harvest_list_req"]
        self.last_list = {"ok": True, "entries": n,
                          "limit": reqs[-1]["limit"] if reqs else self.last_list["limit"]}
        self.log.row("list", what=what, entries=n, read=len(out), ids=[d["match_id"] for d in out])
        return out

    def fetch(self, match_id: str) -> dict:
        self.pace(self.cfg.pace_s)
        self.pump()
        start = len(self.events)
        self.command(FETCH, f"fetch {match_id}", text=match_id)

        def is_done(e: Any) -> bool:
            return (e.kind == "harvest_fetch_done" and e["match_id"] == match_id) or \
                (e.kind == "harvest_timeout" and e["what"] == f"fetch {match_id}")

        done = self.wait_event(is_done, self.cfg.fetch_timeout_s, start=start)
        between = self.events[start:]
        saved = [e for e in between if e.kind == "replay_saved"]
        skipped = [e for e in between if e.kind == "replay_skip"]
        row = {"match_id": match_id, "done": done is not None and done.kind == "harvest_fetch_done",
               "bytes": done["bytes"] if done is not None and done.kind == "harvest_fetch_done" else None,
               "nk_error": done["nk_error"] if done is not None and done.kind == "harvest_fetch_done" else None,
               "saved": saved[-1]["path"] if saved else None, "skipped": skipped[-1]["reason"] if skipped else None}
        if done is None or done.kind == "harvest_timeout":
            row["timeout"] = True
        self.log.row("fetch", **row)
        self.fetched.append(row)
        return row

    # ---- the session ----
    def start(self) -> None:
        self.proc = self._launch()
        self.log.row("launched", pid=getattr(self.proc, "pid", None), features=self.cfg.features, hide=self.cfg.hide)
        pid = getattr(self.proc, "pid", None)
        if self.cfg.awake and self._keep_awake is not None and pid is not None:
            self.awake_proc = self._keep_awake(int(pid))
            self.log.row("awake", ok=self.awake_proc is not None, pid=pid,
                         note="" if self.awake_proc is not None else "caffeinate not started: the Mac may sleep")
        # Every recorder.log line is read through pump() so none is lost: GameProcess.wait_recorder_ready returns
        # at the `hooks armed` line and drops the rest of that poll batch, which on 2026-10-29 20:21 held the
        # `replay hook armed` and `harvest ... armed` lines written in the same second (the run then timed out).
        armed = self.wait_event(lambda e: e.kind in ("harvest_armed", "harvest_off", "inactive"),
                                self.cfg.recorder_wait_s + self.cfg.armed_wait_s, start=0)
        if armed is None:
            why = "no harvest line" if self.proc.alive() else "the game exited during startup"
            raise HarvestError(f"harvest segment not armed: {why} (recorder log: "
                               f"{[e.kind for e in self.events][-5:]})")
        if armed.kind == "inactive":
            raise HarvestError(f"recorder inactive: {armed.data}")
        if armed.kind != "harvest_armed":
            raise HarvestError(f"harvest segment not armed: {armed.data}")
        if not any(e.kind == "replay_armed" for e in self.events):
            raise HarvestError("replay hook not armed (the harvest writes through the replay writer)")
        self.seg = self._attach(armed["name"])
        h = self.seg.header()
        if getattr(self.proc, "pid", None) is not None and h.pid != self.proc.pid:
            raise HarvestError(f"harvest segment of pid {h.pid}, not the launched game ({self.proc.pid})")

    def collect(self, lists: Sequence[tuple[int, int]], summary: dict[str, Any]) -> list[str]:
        """List every page of ``lists``; the ids not listed before in this session, in list order."""
        cfg = self.cfg
        order: list[str] = []
        for cat, filt in lists:
            for page in range(max(1, cfg.pages)):
                got = self.list_page(cat, filt, page)
                summary["lists"] += 1
                for d in got:
                    mid = d["match_id"]
                    if mid not in self.entries:
                        self.entries[mid] = d
                        order.append(mid)
                limit = cfg.limit or MAX_LIMIT
                if len(got) < limit:
                    break
        summary["entries"] += len(order)
        return order

    def skip_why(self, mid: str, d: dict, *, live_ok: bool = False) -> str | None:
        """Why an entry is not a candidate (None: it is): a bad id, running (unless ``live_ok`` / --include-live),
        on disk, with ``--rooms`` a room without the words or a Card Battle / Defense match."""
        cfg = self.cfg
        if not valid_match_id(mid):
            return "bad id"
        if d.get("live") and not (cfg.include_live or live_ok):
            return "live"
        if on_disk(cfg.traces / "replays", mid):
            return "on disk"
        if cfg.rooms and room_ok(d, cfg.rooms) is False:
            return "room"
        if cfg.rooms and not mode_ok(d):
            return "mode"
        return None

    def candidates(self, order: Sequence[str], summary: dict[str, Any]) -> list[str]:
        cands = []
        for mid in order:
            d = self.entries[mid]
            why = self.skip_why(mid, d)
            if why is None and mid in self.pending:
                why = "live pending"  # the watch fetches it once it ended
            if why is None:
                cands.append(mid)
            else:
                self.log.row("skip", match_id=mid, why=why, room=d.get("room"))
        summary["candidates"] += len(cands)
        self.log.row("candidates", n=len(cands), ids=cands)
        return cands

    def count_fetch(self, row: dict, summary: dict[str, Any]) -> None:
        summary["fetched"] += 1
        summary["saved"] += 1 if row["saved"] else 0
        summary["timeouts"] += 1 if row.get("timeout") else 0

    def run(self) -> dict[str, Any]:
        cfg = self.cfg
        summary: dict[str, Any] = {"exit": EXIT_OK, "lists": 0, "entries": 0, "candidates": 0, "fetched": 0,
                                   "saved": 0, "timeouts": 0, "stopped": None, "error": None}
        if cfg.watch_live:
            summary.update({"live_polls": 0, "live_seen": 0, "live_ended": 0, "live_fetched": 0, "live_dropped": 0,
                            "live_pending": 0})
        try:
            self.check_stop()
            if cfg.watch_live:
                self.pending = self.load_pending()
            self.start()
            if cfg.watch_live:
                self.watch(summary)
            else:
                cands = self.candidates(self.collect(cfg.lists, summary), summary)
                if not cfg.dry:
                    for mid in cands:
                        if cfg.max_fetches is not None and summary["fetched"] >= cfg.max_fetches:
                            break
                        self.count_fetch(self.fetch(mid), summary)
        except Stop as e:
            summary["stopped"] = str(e)
            self.log.row("stop", why=str(e))
        except HarvestError as e:
            summary["exit"] = EXIT_FAILED
            summary["error"] = str(e)
            self.log.row("error", why=str(e), dormant=getattr(e, "dormant", False))
        finally:
            if self.proc is not None:
                how = self.proc.quit(cfg.quit_grace_s)
                self.pump()
                self.log.row("quit", how=how)
            if self.awake_proc is not None:  # ``caffeinate -w`` exits with the game anyway; do not leave it behind
                try:
                    if self.awake_proc.poll() is None:
                        self.awake_proc.terminate()
                except OSError:
                    pass
                self.awake_proc = None
            if self.seg is not None:
                self.seg.close()
            if cfg.watch_live:
                summary["live_pending"] = len(self.pending)
        summary.update(self.hide_summary())
        self.log.row("summary", **summary)
        return summary

    # ---- the live watch (``--watch-live``) ----
    def load_pending(self) -> dict[str, dict]:
        """``<traces>/replays/pending_live.json`` of an earlier watch (a restart continues it); a file that does not
        parse is kept as ``pending_live.json.bad`` and the watch starts empty."""
        path = self.cfg.pending_path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            pend = json.loads(raw)["pending"]
            if not isinstance(pend, dict):
                raise TypeError("pending is not an object")
        except (ValueError, KeyError, TypeError) as e:
            bad = path.with_name(path.name + ".bad")
            bad.write_text(raw, encoding="utf-8")
            self.log.row("live_pending_bad", path=str(path), kept=str(bad), why=str(e))
            return {}
        out = {mid: p for mid, p in pend.items() if valid_match_id(mid) and isinstance(p, dict)}
        for p in out.values():
            for k, v in (("first_seen", self.wall()), ("ended_at", None), ("next_at", None), ("attempts", 0),
                         ("lists", ["Live/Any"]), ("last_result", None)):
                p.setdefault(k, v)
            p.setdefault("last_seen", p["first_seen"])
        self.log.row("live_resume", path=str(path), pending=len(out),
                     ended=sum(1 for p in out.values() if p["ended_at"] is not None))
        return out

    def save_pending(self) -> None:
        path = self.cfg.pending_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"version": PENDING_VERSION, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "pending": self.pending}, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def poll_live(self, lists: Sequence[tuple[int, int]], summary: dict[str, Any]) -> None:
        """List each Live list once; new entries that pass the filters become pending (``live_seen``); a pending id
        absent from every list that held it and answered this poll has ended (``live_ended``): its first fetch is due
        ``settle_s`` later (and not before ``live_min_s`` after it was first seen). A list that timed out or answered
        no entries (an NK error answers an empty list) says nothing: no id ends on it."""
        cfg = self.cfg
        summary["live_polls"] += 1
        seen: dict[str, dict] = {}
        in_lists: dict[str, set[str]] = {}
        answered: dict[str, dict] = {}
        for cat, filt in lists:
            name = f"{CATEGORY_NAMES[cat]}/{FILTER_NAMES[filt]}"
            got = self.list_page(cat, filt, 0)
            summary["lists"] += 1
            if not self.last_list.get("ok") or not got:
                continue
            created = [d["created_ms"] for d in got if d.get("created_ms")]
            answered[name] = {"full": self.last_list["entries"] >= self.last_list["limit"],
                              "min_created": min(created) if created else None}
            for d in got:
                seen.setdefault(d["match_id"], d)
                in_lists.setdefault(d["match_id"], set()).add(name)
        now_w = self.wall()
        new: list[str] = []
        skipped: dict[str, int] = {}
        for mid, d in seen.items():
            p = self.pending.get(mid)
            if p is not None:
                p["last_seen"] = now_w
                p["lists"] = sorted(set(p["lists"]) | in_lists[mid])
                if p["ended_at"] is not None:  # listed as running again: not over after all
                    p["ended_at"] = p["next_at"] = None
                    self.log.row("live_back", match_id=mid, attempts=p["attempts"])
                continue
            if mid in self._live_skipped:
                continue
            why = self.skip_why(mid, d, live_ok=True)
            if why is not None:
                self._live_skipped.add(mid)
                skipped[why] = skipped.get(why, 0) + 1
                continue
            self.pending[mid] = {**{k: d.get(k) for k in LIVE_FIELDS}, "first_seen": now_w, "last_seen": now_w,
                                 "ended_at": None, "next_at": None, "attempts": 0, "lists": sorted(in_lists[mid]),
                                 "last_result": None}
            new.append(mid)
            summary["live_seen"] += 1
            self.log.row("live_seen", match_id=mid, room=d.get("room"), players=[d.get("p0"), d.get("p1")],
                         map=d.get("map"), mode=d.get("mode"), created_ms=d.get("created_ms"),
                         lists=sorted(in_lists[mid]))
        ended: list[str] = []
        for mid, p in self.pending.items():
            if p["ended_at"] is not None or mid in seen:
                continue
            asked = set(p["lists"]) & set(answered)
            if not asked:
                continue
            p["ended_at"] = now_w
            p["next_at"] = max(now_w + cfg.settle_s, p["first_seen"] + cfg.live_min_s)
            created = p.get("created_ms")
            # the list holds only the newest running matches (Live/Any: 30, about 45 s of match starts on 2026-10-29):
            # a full list whose entries all started after this one may just have pushed it out while it still runs
            pushed = any(answered[n]["full"] and created and answered[n]["min_created"]
                         and answered[n]["min_created"] > created for n in asked)
            ended.append(mid)
            summary["live_ended"] += 1
            self.log.row("live_ended", match_id=mid, seconds_live=round(p["last_seen"] - p["first_seen"], 1),
                         since_created_s=round(now_w - created / 1000.0, 1) if created else None,
                         pushed_out=bool(pushed), fetch_in_s=round(p["next_at"] - now_w, 1), room=p.get("room"))
        self.log.row("live_poll", answered=sorted(answered), entries=len(seen), new=len(new), ended=len(ended),
                     skipped=skipped, pending=len(self.pending))
        if new or ended or seen:
            self.save_pending()

    def next_due(self) -> tuple[str | None, float | None]:
        """(the pending id due now with the earliest due time or None, the earliest due time of any pending id)."""
        now_w = self.wall()
        best: str | None = None
        wake: float | None = None
        for mid, p in self.pending.items():
            t = p.get("next_at")
            if t is None:
                continue
            if t <= now_w and (best is None or t < self.pending[best]["next_at"]):
                best = mid
            wake = t if wake is None else min(wake, t)
        return best, wake

    @staticmethod
    def fetch_result(row: dict) -> str:
        """``ok`` (a file saved, or the same bytes already on disk), else why not: ``timeout``, ``nk_error``,
        ``empty`` (0 bytes), ``skipped: ...``, ``no file``."""
        if row.get("timeout") or not row.get("done"):
            return "timeout"
        if row.get("nk_error"):
            return "nk_error"
        if not row.get("bytes"):
            return "empty"
        if row.get("saved") or "already holds" in (row.get("skipped") or ""):
            return "ok"
        return f"skipped: {row['skipped']}" if row.get("skipped") else "no file"

    def live_fetch(self, mid: str, summary: dict[str, Any]) -> None:
        cfg = self.cfg
        p = self.pending[mid]
        if p["attempts"] == 0 and on_disk(cfg.traces / "replays", mid):  # fetched from another list meanwhile
            del self.pending[mid]
            self.log.row("live_fetch", match_id=mid, attempt=0, result="on disk")
            self.save_pending()
            return
        p["attempts"] += 1
        row = self.fetch(mid)
        self.count_fetch(row, summary)
        result = self.fetch_result(row)
        self.log.row("live_fetch", match_id=mid, attempt=p["attempts"], result=result, bytes=row["bytes"],
                     saved=row["saved"], room=p.get("room"))
        if result == "ok":
            del self.pending[mid]
            summary["live_fetched"] += 1
        elif p["attempts"] > len(cfg.live_retry_s):
            del self.pending[mid]
            summary["live_dropped"] += 1
            self.log.row("live_dropped", match_id=mid, why=f"no replay after {p['attempts']} attempts (last: {result})",
                         room=p.get("room"), first_seen=p["first_seen"])
        else:
            p["last_result"] = result
            p["next_at"] = self.wall() + cfg.live_retry_s[p["attempts"] - 1]
        self.save_pending()

    def idle(self, until: float) -> None:
        """Wait until ``until`` (:attr:`clock`), 1 s steps, reading recorder.log; the stop file, a dormant recorder
        and the game's exit end the wait."""
        while self.clock() < until:
            self.check_stop()
            if any(e.kind == "dormant" for e in self.pump()):
                raise HarvestError("the recorder went dormant")
            if self.proc is not None and not self.proc.alive():
                raise HarvestError("the game exited")
            self.sleep(min(1.0, max(0.0, until - self.clock())))

    def watch(self, summary: dict[str, Any]) -> None:
        """The live watch: until ``watch_s`` (or the stop file / ``max_fetches``), in this order of priority:
        poll the Live lists every ``live_poll_s``; re-list the other lists every ``every_s`` (new candidates queued as
        in a plain harvest); fetch the pending live id that is due (earliest first); fetch the next queued candidate;
        else wait. Every request (list or fetch) is at least ``pace_s`` after the previous one and only one is ever
        outstanding (each command waits for its answer)."""
        cfg = self.cfg
        live, other = cfg.live_lists(), cfg.other_lists()
        names = [f"{CATEGORY_NAMES[c]}/{FILTER_NAMES[f]}" for c, f in live]
        self.log.row("watch", live_lists=names, lists=[f"{CATEGORY_NAMES[c]}/{FILTER_NAMES[f]}" for c, f in other],
                     watch_s=cfg.watch_s, live_poll_s=cfg.live_poll_s, every_s=cfg.every_s, settle_s=cfg.settle_s,
                     live_min_s=cfg.live_min_s, live_retry_s=list(cfg.live_retry_s), pace_s=cfg.pace_s,
                     rooms=cfg.rooms, dry=cfg.dry, pending=len(self.pending))
        t_end = self.clock() + cfg.watch_s
        next_live = next_other = self.clock()
        queue: list[str] = []
        while True:
            self.check_stop()
            now = self.clock()
            if now >= t_end:
                why = "watch time"
                break
            if cfg.max_fetches is not None and summary["fetched"] >= cfg.max_fetches:
                why = "max fetches"
                break
            if now >= next_live:
                next_live = now + cfg.live_poll_s
                self.poll_live(live, summary)
                continue
            if other and now >= next_other:
                next_other = now + cfg.every_s
                queue.extend(self.candidates(self.collect(other, summary), summary))
                continue
            due, wake_w = self.next_due()
            if not cfg.dry:
                if due is not None:
                    self.live_fetch(due, summary)
                    continue
                while queue and (queue[0] in self.pending or on_disk(cfg.traces / "replays", queue[0])):
                    queue.pop(0)
                if queue:
                    self.count_fetch(self.fetch(queue.pop(0)), summary)
                    continue
            wake = min(next_live, t_end, next_other if other else t_end)
            if wake_w is not None and not cfg.dry:
                wake = min(wake, now + max(0.0, wake_w - self.wall()))
            self.idle(wake)
        self.log.row("watch_end", why=why, pending=len(self.pending), queued=len(queue))

    def hide_summary(self) -> dict[str, Any]:
        """``hide``: the asked mode and the dylib's last ``hide`` line (ok / note; None when it wrote none: an old
        dylib, or ``none``); ``pump_on`` / ``pump_off``: how often the dylib started / stopped pumping the game's HTTP
        manager (the hidden window's frame stalled / ran again). ``hide.warnings``: the dylib's ``hide <mode>:
        warning (...)`` notes (``policy``: this game quits without its window); ``hide.window``: the last line's
        parsed window state (``invisible`` / ``offscreen``: level, frame, on_screen, visible, occlusion_visible), only
        when it has one."""
        lines = [e for e in self.events if e.kind == "hide"]
        last = lines[-1] if lines else None
        pumps = [e for e in self.events if e.kind == "hide_pump"]
        hide: dict[str, Any] = {"mode": self.cfg.hide, "ok": last["ok"] if last else None,
                                "note": last["note"] if last else None, "lines": len(lines)}
        warnings = [e["note"] for e in self.events if e.kind == "hide_warning"]
        if warnings:
            hide["warnings"] = warnings
        window = {k: last[k] for k in WINDOW_KEYS if last is not None and k in last.data}
        if window:
            hide["window"] = window
        return {"hide": hide,
                "pump_on": sum(1 for e in pumps if e["on"]), "pump_off": sum(1 for e in pumps if not e["on"])}


def real_harvester(cfg: HarvestConfig, log: Any) -> Harvester:
    """The real components: ``process.launch`` (features :data:`HARVEST_FEATURES`, ``BTDB_HIDE`` = ``cfg.hide``; the
    segment keeps its default name, the dylib's ``harvest ... armed`` line names it) and :meth:`HarvestSeg.attach`."""
    from bloonsim.btv import process as P

    def launch() -> Any:
        return P.launch(dir=str(cfg.traces), recorder=True, features=cfg.features, hide=cfg.hide)

    return Harvester(cfg, launch=launch, attach=HarvestSeg.attach, log=log, keep_awake=caffeinate)


def caffeinate(pid: int) -> Any:
    """``caffeinate -i -w <pid>``: no idle system sleep while the game process lives (the display may still sleep);
    ``None`` when it cannot be started (not macOS, no binary)."""
    import subprocess

    try:
        return subprocess.Popen(["caffeinate", "-i", "-w", str(int(pid))], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        return None


def preconditions(cfg: HarvestConfig) -> list[str]:
    from bloonsim.btv import process as P

    return P.preconditions(True, stop_file=str(cfg.stop_path()), features=cfg.features)


def summary_ids(rows: Iterable[dict]) -> Sequence[str]:
    return [r["match_id"] for r in rows if r.get("saved")]
