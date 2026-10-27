"""In-process input of the Battles TV auto-recorder (design ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1g).

The user's decision of 2026-10-26 (the global ``CGEventPost`` clicks and an escape reached the terminal in front of
the game): no system-wide mouse or keyboard events; the commands are handed to the recorder dylib inside the game
process, which delivers them to the game's own view. The dylib (``tools/trace/recorder.cpp``, feature ``input`` of
``BTDB_TRACE_FEATURES``) creates a 4 KiB POSIX shared-memory segment, default ``/btdb_input``
(``BTDB_TRACE_INPUT``), and drains it every 10 ms from a ``CFRunLoopTimer`` on the main run loop, i.e. on the AppKit
main thread: per command it builds an ``NSEvent`` for the game window and calls the ``NSGLView``'s own handler
(``mouseDown:``, ``mouseUp:``, ``mouseMoved:``, ``mouseDragged:``, ``keyDown:``, ``keyUp:``).

Layout (little endian; ``InpSeg`` / ``InpCmd`` in recorder.cpp, whose ``static_assert`` offsets the tests pin)::

    0    char[8] magic "BTDBINP1"   8 u32 version (1)   12 u32 size (4096)
    16   u64 cmd_seq          the last command published here (producer: this module)
    24   u64 done_seq         the last command the drain finished (its result is in the slot)
    32   u32 flags            FLAG_ACTIVE 1, FLAG_DORMANT 2, FLAG_MAIN_THREAD 4
    36   u32 last_error, 40 u64 last_err_seq     the last refused command
    48   u64 heartbeat_wall_ns  CLOCK_UPTIME_RAW of the drain's last tick
    56   u32 pid (the game's), 60 u32 n_slots (60), 64..128 reserved
    128  60 commands x 64: u64 seq, u32 kind, u32 button, f32 x, f32 y, u32 keycode, u32 hold_ms, char[16] chars,
         u64 issued_wall_ns, u32 result (0xffffffff pending), u32 crc (zlib.crc32 of bytes 0..56)

Command ``n`` lives in slot ``(n - 1) % 60``; a command is written field by field, its ``seq`` last, then
``cmd_seq``. The crc covers ``seq .. issued_wall_ns``: this process runs natively on arm64 while the game runs
under Rosetta, so the drain does not rely on store order and reads a slot only once seq and crc match.

Coordinates: points of the CAPTURE frame of the game window, top-left origin: the CGWindow bounds including the
title bar, i.e. exactly the click map's window points (``coords = "window"``: the navigator passes them without
adding the window origin). The dylib converts them to the window's base coordinates (bottom-left origin of the
window frame) for ``-[NSEvent locationInWindow]``; the view's own ``convertPoint:fromView:`` then does the game's
flip / offset / scale (statically read: ``-[NSGLView convertPoint:fromView:]`` @0x1008b8f4c).

Refusals (``result``): stale (issued > 2 s before the drain saw it), dormant (the recorder went dormant, or a live
online match runs), no window (no AppDelegate / NSGLView / window / app object yet, or the handler raised), bad
kind, corrupt (the slot never carried a matching crc). :class:`InProcBackend` raises :class:`InputRefused` for
each and :class:`InputTimeout` when the drain does not answer.

Standard library only (``_posixshmem``, ``mmap``, ``zlib``) plus the key-code table of ``bloonsim.screen.backends``.
"""

from __future__ import annotations

import mmap
import os
import struct
import time
import zlib
from dataclasses import dataclass
from typing import Any, Callable

from bloonsim.screen.backends import KEYCODES

DEFAULT_NAME = "btdb_input"
MAGIC = b"BTDBINP1"
VERSION = 1
SIZE = 4096
N_SLOTS = 60
HEADER = 128
CMD_SIZE = 64
CHARS_LEN = 16
MAX_PER_TICK = 20
STALE_S = 2.0
MAX_HOLD_MS = 100
TORN_TICKS = 20

#: ``flags`` bits (kInpFlag* in recorder.cpp)
FLAG_ACTIVE = 1 << 0
FLAG_DORMANT = 1 << 1
FLAG_MAIN_THREAD = 1 << 2

#: command kinds (kInp* in recorder.cpp; 0 = an empty slot)
MOVE, DOWN, UP, CLICK, DRAG_MOVE, KEY_DOWN, KEY_UP, KEY = 1, 2, 3, 4, 5, 6, 7, 8
KIND_NAMES = {MOVE: "move", DOWN: "down", UP: "up", CLICK: "click", DRAG_MOVE: "drag_move", KEY_DOWN: "key_down",
              KEY_UP: "key_up", KEY: "key"}
#: results
OK, STALE, DORMANT, NO_WINDOW, BAD_KIND, CORRUPT = 0, 1, 2, 3, 4, 5
PENDING = 0xFFFFFFFF
RESULT_NAMES = {OK: "ok", STALE: "stale", DORMANT: "dormant", NO_WINDOW: "no window", BAD_KIND: "bad kind",
                CORRUPT: "corrupt"}

#: header byte offsets (``offsetof(InpSeg, ...)``)
OFF_MAGIC, OFF_VERSION, OFF_SIZE, OFF_CMD_SEQ, OFF_DONE_SEQ = 0, 8, 12, 16, 24
OFF_FLAGS, OFF_LAST_ERROR, OFF_LAST_ERR_SEQ, OFF_HEARTBEAT, OFF_PID, OFF_N_SLOTS, OFF_CMDS = 32, 36, 40, 48, 56, 60, 128
#: command byte offsets (``offsetof(InpCmd, ...)``)
C_SEQ, C_KIND, C_BUTTON, C_X, C_Y, C_KEYCODE, C_HOLD_MS, C_CHARS, C_ISSUED, C_RESULT, C_CRC = (0, 8, 12, 16, 20, 24,
                                                                                              28, 32, 48, 56, 60)
SEGMENT_END = OFF_CMDS + N_SLOTS * CMD_SIZE  # 3968 = sizeof(InpSeg)
assert SEGMENT_END == 3968 and SEGMENT_END <= SIZE

_HEAD = struct.Struct("<8sIIQQIIQQII")  # magic .. n_slots (64 bytes)
_CMD = struct.Struct(f"<QIIffII{CHARS_LEN}sQII")
_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
assert _HEAD.size == 64 and _CMD.size == CMD_SIZE

_UPTIME_CLOCK = getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC)


def uptime_ns() -> int:
    """The dylib's clock (``clock_gettime_nsec_np(CLOCK_UPTIME_RAW)``) in ns."""
    return time.clock_gettime_ns(_UPTIME_CLOCK)


#: the characters AppKit puts in a key event of these keys (``-[NSGLView keyDown:]`` reads only the event's
#: characters: one UTF-16 unit, looked up in its special-key map, else typed; an event without characters is
#: ignored, so return / escape / backspace carry their control characters)
_KEY_CHARS = {"space": " ", "return": "\r", "escape": "\x1b", "backspace": "\x7f", "delete": "\x7f", "tab": "\t",
              "minus": "-", "period": ".", "shift": ""}


def key_chars(name: str) -> str:
    """The ``characters`` of the key event for ``name`` (a :data:`KEYCODES` name): the character for a letter,
    digit or punctuation key, the control character AppKit uses for return / escape / backspace / tab."""
    n = name.lower()
    if n in _KEY_CHARS:
        return _KEY_CHARS[n]
    return n if len(n) == 1 else ""


class InputError(RuntimeError):
    """An in-process input command failed (the session turns it into a logged stop: ``btv_input``)."""

    btv_input = True
    dormant = False


class InputNotReady(InputError):
    """No usable input segment (absent, not this launch's, inactive, no heartbeat)."""

    def __init__(self, msg: str, *, dormant: bool = False) -> None:
        super().__init__(msg)
        self.dormant = dormant


class InputRefused(InputError):
    """The drain refused the command (``result``: :data:`STALE`, :data:`DORMANT`, ...)."""

    def __init__(self, seq: int, result: int, what: str = "") -> None:
        self.seq, self.result = seq, result
        self.dormant = result == DORMANT
        super().__init__(f"input command {seq}{' (' + what + ')' if what else ''} refused: "
                         f"{RESULT_NAMES.get(result, str(result))}")


class InputTimeout(InputError):
    """The drain did not finish the command in time (the game is not running its main loop)."""


@dataclass(frozen=True)
class InputHeader:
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

    @property
    def active(self) -> bool:
        return bool(self.flags & FLAG_ACTIVE)

    @property
    def dormant(self) -> bool:
        return bool(self.flags & FLAG_DORMANT)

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
    button: int
    x: float
    y: float
    keycode: int
    hold_ms: int
    chars: str
    issued_wall_ns: int
    result: int
    crc: int

    def crc_ok(self, raw: bytes) -> bool:
        return zlib.crc32(raw[:C_RESULT]) & 0xFFFFFFFF == self.crc


def _shm_open(name: str, flags: int) -> int:
    import _posixshmem  # CPython's POSIX shm (no resource tracker: attaching never unlinks the game's segment)

    return _posixshmem.shm_open("/" + name.lstrip("/"), flags, mode=0o600)


def unlink(name: str) -> bool:
    import _posixshmem

    try:
        _posixshmem.shm_unlink("/" + name.lstrip("/"))
        return True
    except FileNotFoundError:
        return False


def pack_command(seq: int, kind: int, x: float = 0.0, y: float = 0.0, *, button: int = 0, keycode: int = 0,
                 hold_ms: int = 0, chars: str = "", issued_wall_ns: int = 0, result: int = PENDING) -> bytes:
    """One 64-byte slot, crc included."""
    cb = chars.encode("utf-8")
    if len(cb) > CHARS_LEN - 1:
        raise ValueError(f"key characters {chars!r} longer than {CHARS_LEN - 1} bytes")
    body = _CMD.pack(seq, kind, button, float(x), float(y), keycode, hold_ms, cb.ljust(CHARS_LEN, b"\0"),
                     issued_wall_ns, result, 0)
    crc = zlib.crc32(body[:C_RESULT]) & 0xFFFFFFFF
    return body[:C_CRC] + _U32.pack(crc)


def unpack_command(raw: bytes) -> Command:
    seq, kind, button, x, y, keycode, hold_ms, chars, issued, result, crc = _CMD.unpack_from(raw, 0)
    return Command(seq, kind, button, x, y, keycode, hold_ms, chars.split(b"\0", 1)[0].decode("utf-8", "replace"),
                   issued, result, crc)


class InputSeg:
    """This process's side of the segment: :meth:`issue` publishes a command, :meth:`wait_done` waits for its
    result. ``InputSeg.attach(name)`` maps the dylib's segment read-write (``FileNotFoundError`` while the game /
    the ``input`` feature is not running); ``InputSeg(buffer)`` works on any buffer of the layout (tests)."""

    def __init__(self, buf: Any, *, owner: Any = None, name: str | None = None) -> None:
        self.buf = buf
        self._owner = owner
        self.name = name

    @classmethod
    def attach(cls, name: str = DEFAULT_NAME) -> "InputSeg":
        fd = _shm_open(name, os.O_RDWR)
        try:
            m = mmap.mmap(fd, SIZE)
        finally:
            os.close(fd)
        return cls(m, owner=m, name=name)

    def close(self) -> None:
        if self._owner is not None and not self._owner.closed:
            self._owner.close()

    def __enter__(self) -> "InputSeg":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def ready(self) -> bool:
        return bytes(self.buf[OFF_MAGIC:OFF_MAGIC + 8]) == MAGIC

    def header(self) -> InputHeader:
        return InputHeader(*_HEAD.unpack_from(self.buf, 0))

    def command(self, seq: int) -> Command:
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        return unpack_command(bytes(self.buf[off:off + CMD_SIZE]))

    def issue(self, kind: int, x: float = 0.0, y: float = 0.0, *, button: int = 0, keycode: int = 0,
              hold_ms: int = 0, chars: str = "", now_ns: int | None = None) -> int:
        """Publish one command; returns its seq. Raises :class:`InputNotReady` (no magic / wrong version) or
        :class:`InputTimeout` when 60 commands are still unfinished (the ring is full)."""
        if not self.ready():
            raise InputNotReady("input segment not initialised (no magic)")
        h = self.header()
        if h.version != VERSION:
            raise InputNotReady(f"input segment version {h.version} (this module knows {VERSION})")
        if kind not in KIND_NAMES:
            raise ValueError(f"unknown input command kind {kind}")
        seq = h.cmd_seq + 1
        if seq - h.done_seq > N_SLOTS:
            raise InputTimeout(f"input ring full: {h.cmd_seq - h.done_seq} commands unfinished")
        raw = pack_command(seq, kind, x, y, button=button, keycode=keycode, hold_ms=min(int(hold_ms), MAX_HOLD_MS),
                           chars=chars, issued_wall_ns=uptime_ns() if now_ns is None else now_ns)
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        self.buf[off + 8:off + CMD_SIZE] = raw[8:]  # the fields, then the seq, then cmd_seq (the drain also
        self.buf[off:off + 8] = raw[:8]             # checks the crc: no store order is relied on)
        _U64.pack_into(self.buf, OFF_CMD_SEQ, seq)
        return seq

    def result(self, seq: int) -> int | None:
        """The command's result once the drain finished it (``done_seq >= seq``), else None."""
        (done,) = _U64.unpack_from(self.buf, OFF_DONE_SEQ)
        if done < seq:
            return None
        return self.command(seq).result

    def wait_done(self, seq: int, timeout_s: float = 3.0, *, poll_s: float = 0.005,
                  sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                  what: str = "") -> int:
        """Wait for the drain to finish ``seq``: returns :data:`OK`, raises :class:`InputRefused` for any other
        result and :class:`InputTimeout` after ``timeout_s`` (the default is above the drain's 2 s staleness, so a
        command that times out here is refused there, never delivered late)."""
        deadline = clock() + timeout_s
        while True:
            r = self.result(seq)
            if r is not None and r != PENDING:
                if r != OK:
                    raise InputRefused(seq, r, what)
                return r
            if clock() >= deadline:
                raise InputTimeout(f"input command {seq}{' (' + what + ')' if what else ''}: no answer from the "
                                   f"game's drain within {timeout_s:.1f} s")
            sleep(poll_s)


# ------------------------------------------------------------------------------------------------------------------
# the dylib's side, mirrored (tests; recorder.cpp input_open / input_tick are the real thing)
# ------------------------------------------------------------------------------------------------------------------
class InputDrain:
    """Python mirror of recorder.cpp's segment creation and drain tick: :meth:`create` makes a real segment the way
    the dylib does, :meth:`tick` finishes commands exactly as ``input_tick`` (stale, dormant, crc, the deferred
    second half of CLICK / KEY, at most :data:`MAX_PER_TICK` per tick). ``deliver(cmd) -> result`` stands in for the
    handler calls (default: :data:`OK`); ``delivered`` lists ``(kind name, x, y, keycode, chars)`` per handler
    event as the dylib would send them."""

    def __init__(self, buf: Any | None = None, *, name: str | None = None, pid: int | None = None,
                 deliver: Callable[[Command], int] | None = None) -> None:
        self.buf = buf if buf is not None else bytearray(SIZE)
        self.name = name
        self.deliver = deliver
        self.delivered: list[tuple] = []
        self.dormant = False
        self._pending: tuple[Command, int] | None = None
        self._torn = 0
        _HEAD.pack_into(self.buf, 0, b"\0" * 8, VERSION, SIZE, 0, 0, FLAG_ACTIVE, 0, 0, 0,
                        os.getpid() if pid is None else pid, N_SLOTS)
        self.buf[OFF_MAGIC:OFF_MAGIC + 8] = MAGIC  # last: a reader waits for it

    @classmethod
    def create(cls, name: str, **kw: Any) -> "InputDrain":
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

    def deactivate(self) -> None:
        self._flags(0, FLAG_ACTIVE)

    def _complete(self, seq: int, res: int) -> None:
        off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
        _U32.pack_into(self.buf, off + C_RESULT, res)
        if res != OK:
            _U32.pack_into(self.buf, OFF_LAST_ERROR, res)
            _U64.pack_into(self.buf, OFF_LAST_ERR_SEQ, seq)
        _U64.pack_into(self.buf, OFF_DONE_SEQ, seq)

    def _send(self, c: Command, *events: str) -> int:
        res = self.deliver(c) if self.deliver is not None else OK
        if res == OK:
            for ev in events:
                self.delivered.append((ev, c.x, c.y, c.keycode, c.chars))
        return res

    def tick(self, now_ns: int | None = None, *, main_thread: bool = True) -> int:
        """One drain tick; returns the number of commands finished."""
        now = uptime_ns() if now_ns is None else now_ns
        _U64.pack_into(self.buf, OFF_HEARTBEAT, now)
        if main_thread:
            self._flags(FLAG_MAIN_THREAD)
        if self.dormant:
            self._flags(FLAG_DORMANT)
        n = 0
        while n < MAX_PER_TICK:
            if self._pending is not None:
                c, due = self._pending
                if now < due and not self.dormant:
                    break
                self._pending = None
                up = ("rightMouseUp" if c.button == 1 else "mouseUp") if c.kind == CLICK else "keyUp"
                res = DORMANT if self.dormant else self._send(c, up)
                self._complete(c.seq, res)
                n += 1
                continue
            (done,) = _U64.unpack_from(self.buf, OFF_DONE_SEQ)
            (want,) = _U64.unpack_from(self.buf, OFF_CMD_SEQ)
            if want <= done:
                break
            seq = done + 1
            off = OFF_CMDS + ((seq - 1) % N_SLOTS) * CMD_SIZE
            raw = bytes(self.buf[off:off + CMD_SIZE])
            c = unpack_command(raw)
            if c.seq != seq or not c.crc_ok(raw):
                self._torn += 1
                if self._torn < TORN_TICKS:
                    break
                self._torn = 0
                self._complete(seq, CORRUPT)
                n += 1
                continue
            self._torn = 0
            res = self._one(c, now) if main_thread else NO_WINDOW
            if res == DORMANT:
                self._flags(FLAG_DORMANT)
            if self._pending is not None:
                break
            self._complete(seq, res)
            n += 1
        return n

    def _one(self, c: Command, now: int) -> int:
        if c.kind not in KIND_NAMES:
            return BAD_KIND
        if self.dormant:
            return DORMANT
        age = now - c.issued_wall_ns
        if age < -50_000_000 or age > STALE_S * 1e9:
            return STALE
        right = c.button == 1
        names = {MOVE: ("mouseMoved",), DOWN: ("rightMouseDown" if right else "mouseDown",),
                 UP: ("rightMouseUp" if right else "mouseUp",),
                 DRAG_MOVE: ("rightMouseDragged" if right else "mouseDragged",),
                 CLICK: ("mouseMoved", "rightMouseDown" if right else "mouseDown"), KEY_DOWN: ("keyDown",),
                 KEY: ("keyDown",), KEY_UP: ("keyUp",)}[c.kind]
        res = self._send(c, *names)
        if res == OK and c.kind in (CLICK, KEY):
            self._pending = (c, now + min(c.hold_ms, MAX_HOLD_MS) * 1_000_000)
        return res


# ------------------------------------------------------------------------------------------------------------------
# the input backend
# ------------------------------------------------------------------------------------------------------------------
class InProcBackend:
    """The armed input backend of the auto-recorder (``session.armed_backend``): the backend protocol
    (``move / down / up / click / key / sleep``) in WINDOW points (``coords = "window"``), every event one command
    of the segment, each waited for. ``move`` while the left button is down (after ``down``) is a ``DRAG_MOVE``
    (``mouseDragged:``). :meth:`aim` (the session, after every launch) binds the backend to the launched pid: the
    segment is (re)attached and must carry that pid. The session's gates (``GuardedBackend``: stop file, phase,
    denylist, rate cap) stay in front of it."""

    coords = "window"

    def __init__(self, name: str = DEFAULT_NAME, *, seg: InputSeg | None = None, pid: int | None = None,
                 hold_ms: int = 50, timeout_s: float = 3.0, attach: Callable[[str], InputSeg] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 poll_s: float = 0.005) -> None:
        self.name = name
        self.pid = pid
        self.hold_ms = int(hold_ms)
        self.timeout_s = float(timeout_s)
        self._seg = seg
        self._attach = attach or InputSeg.attach
        self._sleep = sleep
        self._clock = clock
        self.poll_s = poll_s
        self._down = False
        self.issued: list[tuple[int, int]] = []  # (seq, kind)

    # ---- the segment ----
    def aim(self, pid: int | None) -> bool:
        """Bind to the launched game (its pid): a relaunch recreates the segment, so the old mapping is dropped."""
        if pid != self.pid:
            self.pid = pid
            self._drop()
        return True

    def _drop(self) -> None:
        if self._seg is not None and self._seg._owner is not None:
            self._seg.close()
            self._seg = None
        self._down = False

    def segment(self) -> InputSeg:
        """The attached segment (attached on first use); :class:`InputNotReady` when it is absent or another
        process's."""
        if self._seg is None:
            try:
                self._seg = self._attach(self.name)
            except FileNotFoundError as e:
                raise InputNotReady(f"no input segment /{self.name.lstrip('/')} (the game runs without the input "
                                    f"feature, or has not loaded the recorder yet)") from e
        seg = self._seg
        if not seg.ready():
            raise InputNotReady("input segment not initialised yet")
        h = seg.header()
        if self.pid is not None and h.pid != self.pid:
            self._drop()
            raise InputNotReady(f"input segment belongs to pid {h.pid}, not the launched game (pid {self.pid})")
        return seg

    def status(self, now_ns: int | None = None, stale_s: float = 2.0) -> tuple[bool, str]:
        """(usable, why not): attached, this launch's, active, not dormant, heartbeat younger than ``stale_s``."""
        try:
            seg = self.segment()
        except InputNotReady as e:
            return False, str(e)
        h = seg.header()
        if h.dormant:
            return False, "input dormant (a live online match was detected): every command is refused"
        if not h.active:
            return False, "input segment not active (the drain timer is not armed)"
        age = h.age_s(now_ns)
        if age > stale_s:
            return False, ("the drain has not run yet (no heartbeat)" if age == float("inf")
                           else f"drain heartbeat {age:.1f} s old (the main run loop is not running)")
        return True, ""

    def wait_ready(self, timeout_s: float = 30.0, *, alive: Callable[[], bool] | None = None,
                   poll_s: float = 0.25) -> tuple[bool, str]:
        """Poll :meth:`status` until usable (True, "") or ``timeout_s`` passes / the game exits (False, why).
        Dormant is final (returned at once)."""
        deadline = self._clock() + timeout_s
        while True:
            ok, why = self.status()
            if ok or "dormant" in why:
                return ok, why
            if alive is not None and not alive():
                return False, f"the game exited ({why})"
            if self._clock() >= deadline:
                return False, f"{why} after {timeout_s:.0f} s"
            self._sleep(poll_s)

    def _do(self, kind: int, x: float = 0.0, y: float = 0.0, *, button: int = 0, keycode: int = 0,
            hold_ms: int = 0, chars: str = "", what: str = "") -> None:
        seg = self.segment()
        if seg.header().dormant:
            raise InputNotReady("input dormant: every command is refused", dormant=True)
        seq = seg.issue(kind, x, y, button=button, keycode=keycode, hold_ms=hold_ms, chars=chars)
        self.issued.append((seq, kind))
        seg.wait_done(seq, self.timeout_s + hold_ms / 1000.0, poll_s=self.poll_s, sleep=self._sleep,
                      clock=self._clock, what=what or KIND_NAMES[kind])

    # ---- the backend protocol ----
    def move(self, x: float, y: float) -> None:
        if self._down:
            self._do(DRAG_MOVE, x, y)
        else:
            self._do(MOVE, x, y)

    def down(self, x: float, y: float) -> None:
        self._do(DOWN, x, y)
        self._down = True

    def up(self, x: float, y: float) -> None:
        try:
            self._do(UP, x, y)
        finally:
            self._down = False

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._do(CLICK, x, y, button=0 if button == "left" else 1, hold_ms=self.hold_ms, what=f"click {button}")

    def key(self, name: str) -> None:
        code = KEYCODES.get(str(name).lower())
        if code is None:
            raise ValueError(f"no key code for {name!r}")
        self._do(KEY, keycode=code, hold_ms=self.hold_ms, chars=key_chars(name), what=f"key {name}")

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)
