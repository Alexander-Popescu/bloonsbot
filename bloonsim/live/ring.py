"""The recorder's shared-memory ring: one slot per committed frame, read per tick.  [IO]

The file channel (``feed.GrowingTraceReader``) delivers a tick 0.5-1.5 s after the client computed it (a zlib chunk
every >= 1 s after a 500 ms writer wait). The recorder (``tools/trace/recorder.cpp``, branch ``live-recorder``) also
copies every ``commit_frame`` buffer (the uncompressed records of one slot's frame plus any metadata records emitted
before it: the bytes the file channel compresses) into a POSIX shared-memory ring; this module reads it.

Layout (G3 plan §4.1, doc removed 2026-11-06; shared byte for byte with ``recorder.cpp``; all little endian):

=====================  ===========  ==========================================================================
offset                 size         field
=====================  ===========  ==========================================================================
0                      64           control block: :data:`CTRL_FMT` + 16 pad bytes: ``magic`` ``version``
                                    ``slot_bytes`` ``n_slots`` ``header_len`` ``match_index`` ``flags``
                                    ``write_seq`` (u64, commits of this match, written last) ``wall_ns_open``
64                     65 472       the trace header JSON of the current match (``header_len`` bytes): exactly the
                                    JSON the file starts with after ``BTDBTRC1`` and its u32 length
65 536 + k x slot      slot_bytes   slot ``k mod n_slots``: :data:`SLOT_FMT` (32 bytes: ``seq`` ``len``
                                    ``crc32`` ``game_slot`` ``kind`` pad ``tick`` ``wall_ns``), then ``len``
                                    payload bytes (capacity ``slot_bytes - 32``)
=====================  ===========  ==========================================================================

Commit ``j`` of a match goes to slot ``j mod n_slots``: the writer stores ``seq = 2j + 1``, the header and payload,
``seq = 2j + 2``, then ``write_seq = j + 1``. A payload larger than the slot's capacity is an *overflow* slot
(``kind`` 1, ``len`` = the size that did not fit, no payload). The reader copies slot ``j``, checks the crc and reads
``seq`` again; it accepts the commit only when ``seq == 2j + 2`` both times and the crc is good. Anything else is
torn (retried on the next poll) unless the slot already holds a later commit (``seq > 2j + 2``) or ``write_seq - j >
n_slots``: the writer lapped the reader, an *overrun*. Overrun, overflow and a new match are :class:`RingGap`;
``feed.FallbackReader`` switches to the file channel on the first two (no tick lost, none repeated) and gives the
third to the caller (a new match is a new importer).

Reader assumptions on the writer (both hold for :class:`RingWriter`; ``recorder.cpp`` follows §4.1): the control
block's magic is written last at open; ``begin_match`` writes the header, then ``match_index``, ``write_seq = 0`` and
the recording flag; ``end_match`` clears the recording flag and sets "match ended". :meth:`RingReader.open` waits for
the magic, the recording flag and a header whose ``match.index`` equals the control block's (a header being
rewritten does not parse or does not match, and is retried).

Clocks: a slot's ``wall_ns`` (and a v6 frame's ``wall_ns``) is ``CLOCK_UPTIME_RAW`` in ns; the reader converts it to
its own ``time.monotonic`` with :func:`uptime_to_monotonic` (the same clock on macOS: the offset is ~0).

CLI (offline; never touches the client)::

    python -m bloonsim.live.ring replay TRACE [--speed 1] [--name N] [--slots 64] [--slot-kb 1024] [--seconds S]
    python -m bloonsim.live.ring info [--name N]

``replay`` writes a recorded trace's commits into a ring in real time (the offline end-to-end test of ``python -m
bloonsim.live.feed watch --channel ring``); ``info`` prints the control block.
"""

from __future__ import annotations

import json
import mmap
import os
import struct
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Iterator

#: default segment name (``BTDB_TRACE_RING``); POSIX name ``/btdb_live``
DEFAULT_NAME = "btdb_live"
MAGIC = b"BTDBRNG1"
VERSION = 1
#: control block: magic version slot_bytes n_slots header_len match_index flags write_seq wall_ns_open (+16 pad)
CTRL_FMT = "<8sIIIIIIQQ"
CTRL_SIZE = 64
HEADER_OFF = CTRL_SIZE
HEADER_AREA = 65_472
DATA_OFF = 65_536
#: slot header: seq len crc32 game_slot kind pad tick wall_ns
SLOT_FMT = "<QIIBBHIQ"
SLOT_HDR = 32
DEFAULT_SLOTS = 64
DEFAULT_SLOT_BYTES = 1024 * 1024
#: ``flags`` bits
FLAG_RECORDING = 1
FLAG_ENDED = 2
FLAG_DORMANT = 4
#: slot ``kind``
KIND_FRAME = 0
KIND_OVERFLOW = 1
#: byte offsets inside the control block (from :data:`CTRL_FMT`)
OFF_MAGIC, OFF_VERSION, OFF_SLOT_BYTES, OFF_N_SLOTS, OFF_HEADER_LEN = 0, 8, 12, 16, 20
OFF_MATCH_INDEX, OFF_FLAGS, OFF_WRITE_SEQ, OFF_WALL_NS_OPEN = 24, 28, 32, 40

_CTRL = struct.Struct(CTRL_FMT)
_SLOT = struct.Struct(SLOT_FMT)
_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
assert _CTRL.size == 48 and _CTRL.size + 16 == CTRL_SIZE and HEADER_OFF + HEADER_AREA == DATA_OFF
assert _SLOT.size == SLOT_HDR

_UPTIME_CLOCK = getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC)


class RingError(RuntimeError):
    """The ring is absent, not a ring, or of another layout version."""


class RingGap(Exception):
    """The ring cannot deliver commit ``seq`` (0-based, of the current match): ``kind`` is ``overrun`` (the writer
    lapped the reader), ``overflow`` (that frame did not fit a slot) or ``match`` (a new match index)."""

    def __init__(self, kind: str, seq: int, detail: str = "") -> None:
        super().__init__(f"ring gap: {kind} at commit {seq}" + (f" ({detail})" if detail else ""))
        self.kind = kind
        self.seq = seq
        self.detail = detail


def shm_name(name: str) -> str:
    """POSIX shared-memory name: a leading slash (``btdb_live`` -> ``/btdb_live``)."""
    return "/" + name.lstrip("/")


def uptime_ns() -> int:
    """The writer's clock (``CLOCK_UPTIME_RAW``, §4.2) in ns."""
    return time.clock_gettime_ns(_UPTIME_CLOCK)


def uptime_to_monotonic(samples: int = 5) -> float:
    """Seconds to add to ``wall_ns / 1e9`` to get the reader's ``time.monotonic()``: the midpoint of the tightest
    of ``samples`` paired readings (monotonic, uptime, monotonic)."""
    best: tuple[float, float] | None = None
    for _ in range(max(1, samples)):
        a = time.monotonic()
        u = time.clock_gettime_ns(_UPTIME_CLOCK)
        b = time.monotonic()
        if best is None or b - a < best[0]:
            best = (b - a, 0.5 * (a + b) - u / 1e9)
    assert best is not None
    return best[1]


def _shm_open(name: str, flags: int) -> int:
    import _posixshmem  # CPython's POSIX shm (no resource tracker: attaching never unlinks the game's segment)

    return _posixshmem.shm_open(shm_name(name), flags, mode=0o600)


def unlink(name: str) -> bool:
    """Remove a segment (True when it existed)."""
    import _posixshmem

    try:
        _posixshmem.shm_unlink(shm_name(name))
        return True
    except FileNotFoundError:
        return False


_unlink = unlink


def segment_size(slot_bytes: int, n_slots: int) -> int:
    return DATA_OFF + int(slot_bytes) * int(n_slots)


# ------------------------------------------------------------------------------------------------------------------
# writer (the Python mirror of recorder.cpp's ring_*; tests and replay)
# ------------------------------------------------------------------------------------------------------------------
class RingWriter:
    """Creates the segment (a stale one of the same name is unlinked first, as the recorder does) and writes commits
    exactly as §4.1 says. ``commit`` never blocks; a payload larger than ``slot_bytes - 32`` becomes an overflow
    slot."""

    def __init__(self, name: str = DEFAULT_NAME, *, slot_bytes: int = DEFAULT_SLOT_BYTES,
                 n_slots: int = DEFAULT_SLOTS) -> None:
        if slot_bytes <= SLOT_HDR or slot_bytes % 8 or n_slots < 1:
            raise ValueError(f"bad ring geometry: {n_slots} x {slot_bytes} bytes")
        self.name = name
        self.slot_bytes = int(slot_bytes)
        self.n_slots = int(n_slots)
        self.size = segment_size(slot_bytes, n_slots)
        _unlink(name)
        fd = _shm_open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        try:
            os.ftruncate(fd, self.size)
            self.buf = mmap.mmap(fd, self.size)
        except BaseException:
            os.close(fd)
            _unlink(name)
            raise
        os.close(fd)
        self.write_seq = 0
        self.match_index = 0
        _CTRL.pack_into(self.buf, 0, b"\0" * 8, VERSION, self.slot_bytes, self.n_slots, 0, 0, 0, 0, uptime_ns())
        self.buf[OFF_MAGIC:OFF_MAGIC + 8] = MAGIC  # last: a reader waits for it

    @property
    def capacity(self) -> int:
        return self.slot_bytes - SLOT_HDR

    def _flags(self) -> int:
        return _U32.unpack_from(self.buf, OFF_FLAGS)[0]

    def _set_flags(self, v: int) -> None:
        _U32.pack_into(self.buf, OFF_FLAGS, v)

    def begin_match(self, header_json: bytes, match_index: int) -> None:
        if len(header_json) > HEADER_AREA:
            raise ValueError(f"header JSON {len(header_json)} bytes > {HEADER_AREA}")
        self._set_flags(self._flags() & ~FLAG_RECORDING)  # no reader trusts the old write_seq meanwhile
        _U32.pack_into(self.buf, OFF_HEADER_LEN, len(header_json))
        self.buf[HEADER_OFF:HEADER_OFF + len(header_json)] = header_json
        _U32.pack_into(self.buf, OFF_MATCH_INDEX, int(match_index))
        _U64.pack_into(self.buf, OFF_WRITE_SEQ, 0)
        self._set_flags((self._flags() & ~(FLAG_ENDED | FLAG_DORMANT)) | FLAG_RECORDING)
        self.write_seq = 0
        self.match_index = int(match_index)

    def commit(self, payload: bytes, game_slot: int, tick: int, wall_ns: int) -> int:
        """Write commit ``write_seq``; returns its index."""
        j = self.write_seq
        off = DATA_OFF + (j % self.n_slots) * self.slot_bytes
        _U64.pack_into(self.buf, off, 2 * j + 1)
        n = len(payload)
        if n > self.capacity:
            _SLOT.pack_into(self.buf, off, 2 * j + 1, n, 0, game_slot & 0xFF, KIND_OVERFLOW, 0, tick & 0xFFFFFFFF,
                            wall_ns)
        else:
            _SLOT.pack_into(self.buf, off, 2 * j + 1, n, zlib.crc32(payload), game_slot & 0xFF, KIND_FRAME, 0,
                            tick & 0xFFFFFFFF, wall_ns)
            self.buf[off + SLOT_HDR:off + SLOT_HDR + n] = payload
        _U64.pack_into(self.buf, off, 2 * j + 2)
        self.write_seq = j + 1
        _U64.pack_into(self.buf, OFF_WRITE_SEQ, self.write_seq)
        return j

    def end_match(self, *, dormant: bool = False) -> None:
        self._set_flags((self._flags() & ~FLAG_RECORDING) | FLAG_ENDED | (FLAG_DORMANT if dormant else 0))

    def slot_offset(self, j: int) -> int:
        return DATA_OFF + (j % self.n_slots) * self.slot_bytes

    def close(self, unlink: bool = True) -> None:
        if not self.buf.closed:
            self.buf.close()
        if unlink:
            _unlink(self.name)

    def __enter__(self) -> "RingWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close(True)


# ------------------------------------------------------------------------------------------------------------------
# reader
# ------------------------------------------------------------------------------------------------------------------
def read_control(buf: Any) -> dict[str, Any]:
    magic, version, slot_bytes, n_slots, header_len, match_index, flags, write_seq, wall_ns_open = \
        _CTRL.unpack_from(buf, 0)
    return {"magic": magic, "version": version, "slot_bytes": slot_bytes, "n_slots": n_slots,
            "header_len": header_len, "match_index": match_index, "flags": flags, "write_seq": write_seq,
            "wall_ns_open": wall_ns_open}


class RingReader:
    """Reads the ring commit by commit. ``poll()`` has the contract of ``GrowingTraceReader.poll``: the new
    snapshots in tick order, ``t_read`` = the poll's clock time, ``t_source`` from the frames' wall clock (the
    slot's ``wall_ns``, or a v6 frame's own) on the reader's clock. Raises :class:`RingGap`; a torn slot is retried
    on the next poll. Snapshots decoded before a gap in the same poll are returned; the gap is raised by the next
    poll."""

    channel = "ring"

    def __init__(self, name: str = DEFAULT_NAME, *, clock: Callable[[], float] = time.monotonic,
                 wall_offset_s: float | None = None) -> None:
        self.name = name
        self.clock = clock
        self.wall_offset_s = wall_offset_s
        self.buf: mmap.mmap | None = None
        self.header: dict[str, Any] | None = None
        self.header_bytes = b""
        self.match_index: int | None = None
        self.slot_bytes = 0
        self.n_slots = 0
        self.next = 0  # the next commit to read
        self.stream: Any = None
        self.ended = False
        self.dormant = False
        self._gap: RingGap | None = None
        # counters
        self.commits = 0
        self.bytes_read = 0
        self.torn = 0
        self.polls = 0

    # ---- opening ----
    def _map(self) -> bool:
        try:
            fd = _shm_open(self.name, os.O_RDONLY)
        except FileNotFoundError:
            return False
        try:
            size = os.fstat(fd).st_size
            if size < DATA_OFF:
                return False
            buf = mmap.mmap(fd, size, prot=mmap.PROT_READ)
        finally:
            os.close(fd)
        c = read_control(buf)
        if c["magic"] != MAGIC:
            buf.close()
            return False
        if c["version"] != VERSION:
            buf.close()
            raise RingError(f"ring {self.name}: layout version {c['version']}, reader {VERSION}")
        if segment_size(c["slot_bytes"], c["n_slots"]) > size or c["slot_bytes"] <= SLOT_HDR:
            buf.close()
            raise RingError(f"ring {self.name}: {c['n_slots']} x {c['slot_bytes']} does not fit {size} bytes")
        self.buf = buf
        self.slot_bytes, self.n_slots = c["slot_bytes"], c["n_slots"]
        return True

    def _try_header(self) -> bool:
        assert self.buf is not None
        c = read_control(self.buf)
        if not c["flags"] & FLAG_RECORDING:
            self.dormant = bool(c["flags"] & FLAG_DORMANT)
            return False
        n = c["header_len"]
        if not 0 < n <= HEADER_AREA:
            return False
        raw = bytes(self.buf[HEADER_OFF:HEADER_OFF + n])
        c2 = read_control(self.buf)
        if (c2["match_index"], c2["header_len"]) != (c["match_index"], n) or not c2["flags"] & FLAG_RECORDING:
            return False
        try:
            hdr = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return False
        if int((hdr.get("match") or {}).get("index", -1)) != int(c["match_index"]):
            return False
        self._start(hdr, raw, int(c["match_index"]))
        return True

    def _start(self, hdr: dict[str, Any], raw: bytes, index: int) -> None:
        from bloonsim.live.feed import RecordStream

        self.header, self.header_bytes, self.match_index = hdr, raw, index
        self.next = 0
        self.ended = False
        self._gap = None
        self.stream = RecordStream(hdr, wall_offset_s=self.wall_offset_s)

    def open(self, wait_s: float = 0.0) -> "RingReader":
        """Map the segment and read the current match's header; waits up to ``wait_s`` for the magic, the recording
        flag and a consistent header. Raises ``TimeoutError`` (``FileNotFoundError`` when the segment never
        appeared) or :class:`RingError`."""
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            if self.buf is None:
                self._map()
            if self.buf is not None and self._try_header():
                return self
            if time.monotonic() >= deadline:
                if self.buf is None:
                    raise FileNotFoundError(f"no ring {shm_name(self.name)} (recorder not running, or "
                                            f"BTDB_TRACE_RING=off)")
                why = "dormant" if self.dormant else "no match recording"
                raise TimeoutError(f"ring {shm_name(self.name)}: {why} after {wait_s:.1f} s")
            time.sleep(0.01)

    def control(self) -> dict[str, Any]:
        if self.buf is None:
            raise RuntimeError("ring not open")
        return read_control(self.buf)

    def check_match(self) -> None:
        """Raise ``RingGap("match")`` when the writer started another match (cheap: the control block only)."""
        c = self.control()
        if c["match_index"] != self.match_index or c["write_seq"] < self.next:
            raise RingGap("match", self.next, f"match index {self.match_index} -> {c['match_index']}")
        if c["flags"] & FLAG_ENDED:
            self.ended = True

    # ---- reading ----
    def _copy(self, off: int, n: int) -> bytes:
        """Copy ``n`` payload bytes of the slot at ``off`` (a seam for the torn-copy test)."""
        assert self.buf is not None
        return self.buf[off + SLOT_HDR:off + SLOT_HDR + n]

    def poll(self) -> list[Any]:
        if self.buf is None or self.stream is None:
            raise RuntimeError("ring not open (call open())")
        if self._gap is not None:
            g, self._gap = self._gap, None
            raise g
        self.polls += 1
        t_read = self.clock()
        c = read_control(self.buf)
        if c["match_index"] != self.match_index or c["write_seq"] < self.next:
            raise RingGap("match", self.next, f"match index {self.match_index} -> {c['match_index']}")
        if c["flags"] & FLAG_ENDED:
            self.ended = True
        w = c["write_seq"]
        if w - self.next > self.n_slots:
            raise RingGap("overrun", self.next, f"write_seq {w}, {self.n_slots} slots")
        out: list[Any] = []
        buf = self.buf
        while self.next < w:
            j = self.next
            off = DATA_OFF + (j % self.n_slots) * self.slot_bytes
            want = 2 * j + 2
            s1 = _U64.unpack_from(buf, off)[0]
            if s1 != want:
                if s1 > want:
                    return self._defer(out, RingGap("overrun", j, "slot already rewritten"))
                self.torn += 1
                break  # being written: the next poll retries
            _seq, n, crc, _game_slot, kind, _pad, _tick, wall_ns = _SLOT.unpack_from(buf, off)
            if kind == KIND_OVERFLOW:
                if _U64.unpack_from(buf, off)[0] != want:
                    self.torn += 1
                    break
                return self._defer(out, RingGap("overflow", j, f"{n} bytes > slot capacity "
                                                                f"{self.slot_bytes - SLOT_HDR}"))
            if kind != KIND_FRAME or n > self.slot_bytes - SLOT_HDR:
                self.torn += 1
                break
            payload = self._copy(off, n)
            s2 = _U64.unpack_from(buf, off)[0]
            if s2 != want or zlib.crc32(payload) != crc:
                self.torn += 1
                break
            self.next = j + 1
            self.commits += 1
            self.bytes_read += n
            out.extend(self.stream.feed(payload, t_read, wall_ns))
        return out

    def _defer(self, out: list[Any], gap: RingGap) -> list[Any]:
        if out:
            self._gap = gap
            return out
        raise gap

    def close(self) -> None:
        if self.buf is not None and not self.buf.closed:
            self.buf.close()
        self.buf = None

    def __enter__(self) -> "RingReader":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ------------------------------------------------------------------------------------------------------------------
# recorded traces as commits (replay, tests)
# ------------------------------------------------------------------------------------------------------------------
def trace_header_bytes(path: str | Path) -> bytes:
    """The header JSON of a ``.btrace`` exactly as stored (the ring's header area holds the same bytes)."""
    with Path(path).open("rb") as fh:
        head = fh.read(12)
        if len(head) < 12 or head[:8] != b"BTDBTRC1":
            raise ValueError(f"{path}: not a btdb trace")
        (n,) = _U32.unpack_from(head, 8)
        js = fh.read(n)
        if len(js) < n:
            raise ValueError(f"{path}: truncated header")
        return js


def iter_commits(path: str | Path) -> Iterator[tuple[bytes, int, int]]:
    """The commits of a recorded trace as the recorder made them: ``(payload, game_slot, tick)``. A commit ends at
    each ``frame_end`` (one slot's frame and the metadata records emitted before it); the leading ``match`` /
    ``note`` records of ``begin_match`` are their own commit (slot 0, tick 0)."""
    from bloonsim.trace import format as F
    from bloonsim.trace.reader import iter_raw_records

    cur = bytearray()
    lead = True
    with Path(path).open("rb") as fh:
        head = fh.read(12)
        fh.read(_U32.unpack_from(head, 8)[0])  # the header (any version: the ring copies it verbatim)
        for t, payload in iter_raw_records(fh):
            if lead and t not in (F.R_MATCH, F.R_NOTE) and cur:
                yield bytes(cur), 0, 0
                cur.clear()
            lead = lead and t in (F.R_MATCH, F.R_NOTE)
            cur += struct.pack("<HHI", t, 0, len(payload)) + payload
            if t == F.R_FRAME_END:
                slot, tick = struct.unpack_from("<BI", payload, 0)
                yield bytes(cur), slot, tick
                cur.clear()
    if cur:
        yield bytes(cur), 0, 0


def replay(path: str | Path, *, name: str = DEFAULT_NAME, speed: float = 1.0, slot_bytes: int = DEFAULT_SLOT_BYTES,
           n_slots: int = DEFAULT_SLOTS, seconds: float | None = None, keep: bool = False,
           out: Callable[[str], None] = print, writer: RingWriter | None = None) -> dict[str, Any]:
    """Write ``path``'s commits into the ring ``name`` in real time: the frame of trace tick ``k`` is committed
    ``(k - k0) / (60 x speed)`` s after the first, stamped with the uptime clock (``wall_ns``). Stops after
    ``seconds`` (None: the whole trace); ``end_match`` at the end; the segment is unlinked unless ``keep``."""
    hdr_bytes = trace_header_bytes(path)
    hdr = json.loads(hdr_bytes.decode("utf-8"))
    index = int((hdr.get("match") or {}).get("index", 1))
    w = writer or RingWriter(name, slot_bytes=slot_bytes, n_slots=n_slots)
    out(f"ring {shm_name(name)}: {w.n_slots} x {w.slot_bytes // 1024} KiB, match {index}, speed {speed:g}")
    w.begin_match(hdr_bytes, index)
    t0 = time.monotonic()
    k0: int | None = None
    n = overflows = 0
    last_tick = 0
    try:
        for payload, slot, tick in iter_commits(path):
            if tick:
                if k0 is None:
                    k0 = tick
                due = t0 + (tick - k0) / (60.0 * speed)
                if seconds is not None and due - t0 > seconds:
                    break
                rest = due - time.monotonic()
                if rest > 0:
                    time.sleep(rest)
                last_tick = tick
            if len(payload) > w.capacity:
                overflows += 1
            w.commit(payload, slot, tick, uptime_ns())
            n += 1
    finally:
        w.end_match()
        if writer is None:
            w.close(unlink=not keep)
    summary = {"commits": n, "overflows": overflows, "last_tick": last_tick, "wall_s": round(time.monotonic() - t0, 3),
               "name": shm_name(name), "kept": bool(keep)}
    out(json.dumps(summary))
    return summary


def info(name: str = DEFAULT_NAME) -> dict[str, Any]:
    """The control block, the header's ``match`` and the newest slot header (with its age on the uptime clock)."""
    r = RingReader(name)
    if not r._map():
        raise FileNotFoundError(f"no ring {shm_name(name)}")
    try:
        assert r.buf is not None
        c = read_control(r.buf)
        c["magic"] = c["magic"].decode("ascii", "replace")
        c["flag_names"] = [k for k, b in (("recording", FLAG_RECORDING), ("ended", FLAG_ENDED),
                                          ("dormant", FLAG_DORMANT)) if c["flags"] & b]
        n = c["header_len"]
        try:
            c["match"] = json.loads(bytes(r.buf[HEADER_OFF:HEADER_OFF + n]).decode("utf-8")).get("match") if n else None
        except ValueError:
            c["match"] = "unreadable"
        if c["write_seq"]:
            j = c["write_seq"] - 1
            off = DATA_OFF + (j % c["n_slots"]) * c["slot_bytes"]
            seq, ln, crc, gslot, kind, _p, tick, wall_ns = _SLOT.unpack_from(r.buf, off)
            c["newest"] = {"commit": j, "seq": seq, "len": ln, "crc32": crc, "game_slot": gslot, "kind": kind,
                           "tick": tick, "wall_ns": wall_ns,
                           "age_ms": round((uptime_ns() - wall_ns) / 1e6, 3) if wall_ns else None}
        return c
    finally:
        r.close()


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="the recorder's shared-memory ring (offline tools)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="write a recorded trace into a ring in real time")
    rp.add_argument("trace")
    rp.add_argument("--speed", type=float, default=1.0)
    rp.add_argument("--name", default=DEFAULT_NAME)
    rp.add_argument("--slots", type=int, default=DEFAULT_SLOTS)
    rp.add_argument("--slot-kb", type=int, default=DEFAULT_SLOT_BYTES // 1024)
    rp.add_argument("--seconds", type=float, default=None, help="stop after this much replay time")
    rp.add_argument("--keep", action="store_true", help="leave the segment for `info` (unlink it with a new replay)")
    ip = sub.add_parser("info", help="print the control block")
    ip.add_argument("--name", default=DEFAULT_NAME)
    a = ap.parse_args(argv)
    if a.cmd == "replay":
        replay(a.trace, name=a.name, speed=a.speed, slot_bytes=a.slot_kb * 1024, n_slots=a.slots, seconds=a.seconds,
               keep=a.keep)
        return 0
    try:
        print(json.dumps(info(a.name), indent=1, default=str))
    except FileNotFoundError as e:
        print(e)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
