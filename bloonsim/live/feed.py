"""Live feeds: snapshots from the recorder -> imported state -> Observation, with the screen loop's interface.  [IO]

Channels. Both decode the same record stream with :class:`RecordStream` (records -> metadata list,
``trace.reader.FrameAssembler``, :class:`TickGrouper`: the frames of both slots grouped by tick):

* file: :class:`GrowingTraceReader` reads the growing ``.btrace`` of the current match incrementally: it waits for
  the header, then decodes every *complete* zlib chunk past its offset (a chunk being written is left for the next
  poll). The recorder flushes a chunk when 1 MiB is pending or 1 s passed (its writer thread waits on a 500 ms
  condition), so a tick reaches the reader 0.5-1.5 s after the client computed it.
* ring: ``ring.RingReader`` reads the recorder's shared-memory ring (G3 plan §4.1, doc removed 2026-11-06): one slot
  per committed frame, so a tick is readable as soon as the client committed it. :class:`FallbackReader` wraps it:
  on an overrun or an oversized frame it switches to the file of the same match (no tick lost, none repeated).
  :func:`open_live` picks the channel (``auto``: the ring when it is recording the newest trace's match).

Source time: a frame stamped with the client's wall clock (a ring slot's ``wall_ns``, a v6 frame's ``wall_ns``) gives
the exact ``t_source`` (``ring.uptime_to_monotonic``); otherwise :class:`MemoryFeed` anchors the game clock to the
best-delivered tick (``source_kind`` ``"wall"`` / ``"anchored"`` on every :class:`MemEstimate`).

* :class:`MemoryFeed`: the live feed over a reader of either channel (never touches the client: it only reads a
  file and a shared-memory segment the recorder writes, the segment mapped read-only).
* :class:`ReplayFeed`: a recorded trace played in real time (tick ``k`` is released ``k / 60`` s after the start,
  scaled by ``speed``), for offline tests of the whole live stack without the client.

Both offer what ``screen.live.ObservationPipeline`` offers a ``LiveLoop``: ``step() -> StampedObservation`` (the
monotonic timestamps ``t_capture_start`` = when the client produced the tick, ``t_capture_end`` / ``t_dequeued`` =
when the reader got it, ``t_perceived`` = imported, ``t_built`` = Observation ready), a ``FreshnessLog`` that
records every step (``stages_ms``: capture = delivery delay, perceive = import, build = Observation),
``slot_kwargs()`` (``{"reaction_delay_ticks": n}``) and ``decision_kwargs()`` (``react_stamp_ticks``, ``latency_s``).
"""

from __future__ import annotations

import collections
import json
import math
import struct
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from bloonsim.live.memstate import LiveSnapshot
from bloonsim.live.ring import DEFAULT_NAME as RING_NAME
from bloonsim.live.ring import RingError, RingGap, RingReader, trace_header_bytes
from bloonsim.screen.live import TICKS_PER_SECOND, FreshnessLog, StampedObservation
from bloonsim.trace import format as F

#: E2 measurement (docs/io): click -> verified Observation, the actuation part of the reaction
DEFAULT_ACTUATE_S = 0.171
#: :func:`open_live` / ``watch --channel``
CHANNELS = ("auto", "ring", "file")
DEFAULT_TRACE_DIR = "game_data/traces"
#: records that describe the trace (kept in ``RecordStream.records``, not assembled into frames)
_META_TYPES = (F.R_MATCH, F.R_TYPENAMES, F.R_CLASS, F.R_NOTE, F.R_SETUP)
_REC = struct.Struct("<HHI")
_FRAME_END_TAIL = struct.Struct("<HHIBI")  # a frame_end record (8-byte header + slot u8 + tick u32): 13 bytes


# ------------------------------------------------------------------------------------------------------------------
# snapshot sources
# ------------------------------------------------------------------------------------------------------------------
class TickGrouper:
    """Incremental ``trace.diff.group_ticks``: frames in file order -> snapshots once both slots reached the tick
    (a slot more than ``lag_limit`` ticks behind is no longer waited for)."""

    def __init__(self, slots: tuple[int, ...] = (0, 1), lag_limit: int = 600) -> None:
        self.pending: dict[int, dict[int, Any]] = {}
        self.latest = {s: -1 for s in slots}
        self.lag_limit = lag_limit

    def feed(self, fr: Any) -> list[tuple[int, dict[int, Any]]]:
        self.pending.setdefault(fr.tick, {})[fr.slot] = fr
        self.latest[fr.slot] = fr.tick
        top = max(self.latest.values())
        for s in [s for s, v in self.latest.items() if top - v > self.lag_limit]:
            del self.latest[s]
        ready = min(self.latest.values()) if self.latest else top
        out = []
        for t in sorted(k for k in self.pending if k <= ready):
            out.append((t, self.pending.pop(t)))
        return out


class RecordStream:
    """The decode loop of both channels: raw records (a file chunk's decompressed bytes, a ring slot's payload; a
    record may continue in the next ``feed``) -> metadata ``records``, frames (``FrameAssembler``), snapshots
    (``TickGrouper``).

    ``feed(raw, t_read, wall_ns=0)``: the new snapshots, ``t_read`` stamped. A frame's wall clock is its own v6
    ``wall_ns`` when nonzero, else the ``wall_ns`` given (a ring slot's); a snapshot's ``t_source`` is the newest of
    its frames' (the time the tick became complete) as ``wall_ns / 1e9 + wall_offset_s`` (default
    ``ring.uptime_to_monotonic()``, taken at the first stamp), NaN when no frame is stamped.

    ``skip_until_tick``: frames with ``tick <= skip_until_tick`` are not decoded (only their ``frame`` record) and
    give no snapshot: the file fallback resuming after the ticks the ring delivered. :meth:`skippable` tells a reader
    that a whole recorder chunk lies before that tick."""

    def __init__(self, header: dict[str, Any], *, wall_offset_s: float | None = None,
                 skip_until_tick: int | None = None, lag_limit: int = 600) -> None:
        from bloonsim.trace.reader import FrameAssembler

        self.header = header
        self.schemas: dict[int, F.Schema] = F.schema_from_header(header)
        aircraft = F.R_AIRCRAFT in self.schemas
        for t, s in F.SCHEMAS.items():
            self.schemas.setdefault(t, s)
        self._structs = {t: struct.Struct(s.fmt) for t, s in self.schemas.items()}
        self._fa = FrameAssembler(aircraft=aircraft)
        self._grp = TickGrouper(lag_limit=lag_limit)
        if skip_until_tick is not None:  # as if every frame up to it had been grouped (no slot looks lagging)
            self._grp.latest = {s: int(skip_until_tick) for s in self._grp.latest}
        self.records: list[tuple[int, dict[str, Any]]] = []  # metadata records (match, typenames, setup, ...)
        self.buf = b""
        self.seq = 0
        self.wall_offset_s = wall_offset_s
        self.skip_until_tick = skip_until_tick
        self._skip_frame = False
        self._wall: dict[tuple[int, int], int] = {}
        self.frames = 0
        self.frames_skipped = 0

    def _offset(self) -> float:
        if self.wall_offset_s is None:
            from bloonsim.live.ring import uptime_to_monotonic

            self.wall_offset_s = uptime_to_monotonic()
        return self.wall_offset_s

    def skippable(self, raw: bytes) -> bool:
        """True when ``raw`` (one whole chunk of a recorder-written file: chunks hold whole commits) ends with a
        ``frame_end`` at least ``lag_limit`` ticks before ``skip_until_tick``, and no record or frame is open: none
        of its frames would give a snapshot, so the reader need not parse it."""
        if self.skip_until_tick is None or self.buf or self._skip_frame or self._fa.cur is not None or len(raw) < 13:
            return False
        t, _z, ln, _slot, tick = _FRAME_END_TAIL.unpack_from(raw, len(raw) - 13)
        return t == F.R_FRAME_END and ln == 5 and tick + self._grp.lag_limit <= self.skip_until_tick

    def feed(self, raw: bytes, t_read: float, wall_ns: int = 0) -> list[LiveSnapshot]:
        from bloonsim.trace.reader import decode_record

        out: list[LiveSnapshot] = []
        buf = self.buf + raw if self.buf else raw
        off, n = 0, len(buf)
        skip = self.skip_until_tick
        schemas, structs = self.schemas, self._structs
        while off + 8 <= n:
            t, _z, ln = _REC.unpack_from(buf, off)
            if off + 8 + ln > n:
                break
            p0 = off + 8
            off = p0 + ln
            if self._skip_frame:
                if t == F.R_FRAME_END:
                    self._skip_frame = False
                continue
            if t not in schemas:
                continue
            d = decode_record(t, buf[p0:off], schemas[t], structs[t])
            if t in _META_TYPES:
                self.records.append((t, d))
                continue
            if skip is not None and t == F.R_FRAME and d["tick"] <= skip:
                self._skip_frame = True
                self.frames_skipped += 1
                continue
            fr = self._fa.feed(t, d)
            if fr is None:
                continue
            self.frames += 1
            ns = int(fr.frame.get("wall_ns") or 0) or int(wall_ns or 0)
            if ns:
                self._wall[(fr.slot, fr.tick)] = ns
            for tick, by_slot in self._grp.feed(fr):
                stamps = [self._wall.pop((s, tick), 0) for s in by_slot] if self._wall else ()
                top = max(stamps) if stamps else 0
                t_src = top / 1e9 + self._offset() if top else math.nan
                out.append(LiveSnapshot(tick=int(tick), frames=by_slot, t_read=t_read, t_source=t_src, seq=self.seq))
                self.seq += 1
        self.buf = buf[off:]
        return out


def _parse_trace_header(fh: Any) -> tuple[dict[str, Any], int] | None:
    """(header, offset of the first chunk) of a ``.btrace`` being written, or None while the header is incomplete."""
    head = fh.read(12)
    if len(head) < 12 or head[:8] != F.MAGIC:
        return None
    (n,) = struct.unpack("<I", head[8:12])
    js = fh.read(n)
    if len(js) < n:
        return None
    return json.loads(js.decode("utf-8")), 12 + n


class GrowingTraceReader:
    """Reads a ``.btrace`` that the recorder is still writing (complete chunks only). ``poll()`` returns the new
    snapshots (tick order) with ``t_read`` = the monotonic time of the poll that decoded them (and ``t_source`` when
    the frames carry ``wall_ns``, format v6). ``skip_until_tick``: see :class:`RecordStream` (the fallback after the
    ring; whole chunks of a recorder-written file before that tick are only decompressed)."""

    channel = "file"

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.monotonic,
                 wall_offset_s: float | None = None, skip_until_tick: int | None = None) -> None:
        self.path = Path(path)
        self.clock = clock
        self.wall_offset_s = wall_offset_s
        self.skip_until_tick = skip_until_tick
        self.header: dict[str, Any] | None = None
        self.schemas: dict[int, F.Schema] = {}
        self.stream: RecordStream | None = None
        self.offset = 0
        self.bytes_read = 0
        self.chunks = 0
        self.chunks_skipped = 0
        self._chunk_skip = False

    @property
    def records(self) -> list[tuple[int, dict[str, Any]]]:
        return self.stream.records if self.stream is not None else []

    @property
    def seq(self) -> int:
        return self.stream.seq if self.stream is not None else 0

    def _read_header(self, fh: Any) -> bool:
        got = _parse_trace_header(fh)
        if got is None:
            return False
        self.header, self.offset = got
        self.stream = RecordStream(self.header, wall_offset_s=self.wall_offset_s,
                                   skip_until_tick=self.skip_until_tick)
        self.schemas = self.stream.schemas
        # only the recorder writes whole commits per chunk (the Python TraceWriter cuts chunks anywhere)
        self._chunk_skip = self.skip_until_tick is not None and str(self.header.get("game", "")).startswith("BTDB")
        return True

    def poll(self) -> list[LiveSnapshot]:
        if not self.path.exists():
            return []
        out: list[LiveSnapshot] = []
        with self.path.open("rb") as fh:
            if self.header is None:
                if not self._read_header(fh):
                    return []
            assert self.stream is not None
            fh.seek(self.offset)
            while True:
                h = fh.read(12)
                if len(h) < 12 or h[:4] != F.CHUNK_MAGIC:
                    break
                raw_len, comp_len = struct.unpack("<II", h[4:])
                comp = fh.read(comp_len)
                if len(comp) < comp_len:
                    break  # the recorder is still writing this chunk
                data = zlib.decompress(comp)
                self.offset += 12 + comp_len
                self.bytes_read += 12 + comp_len
                self.chunks += 1
                if self._chunk_skip and self.stream.skippable(data):
                    self.chunks_skipped += 1
                    continue
                out.extend(self.stream.feed(data, self.clock()))
        return out


class FallbackReader:
    """The ring with the file as fallback: snapshots from ``ring`` (a ``ring.RingReader``, opened) until it reports
    an ``overrun`` or ``overflow`` gap, then from a :class:`GrowingTraceReader` on ``trace_path`` (the same match),
    which resumes after the last tick delivered (``degraded`` set, the gap in ``gaps``). Every tick is delivered
    once: snapshots with ``tick <=`` the last one delivered are dropped. A ``match`` gap (a new match on the ring) is
    raised to the caller, also while degraded (the control block is checked on every poll). ``prefetch()`` reads
    ahead into a backlog that the next ``poll()`` returns first (``open_live`` drains the ring while it waits for
    the file's setup records)."""

    def __init__(self, ring: RingReader, trace_path: str | Path | None = None, *,
                 wall_offset_s: float | None = None) -> None:
        self.ring = ring
        self.path = Path(trace_path) if trace_path is not None else None
        self.clock = ring.clock
        self.wall_offset_s = wall_offset_s if wall_offset_s is not None else ring.wall_offset_s
        self.file: GrowingTraceReader | None = None
        self.degraded = False
        self.gaps: list[dict[str, Any]] = []
        self.last_tick: int | None = None
        self.seq = 0
        self._gap: RingGap | None = None
        self._backlog: list[LiveSnapshot] = []
        self._lock = threading.Lock()

    @property
    def channel(self) -> str:
        return "ring>file" if self.file is not None else "ring"

    @property
    def header(self) -> dict[str, Any] | None:
        return self.ring.header

    @property
    def ended(self) -> bool:
        return self.ring.ended

    def poll(self) -> list[LiveSnapshot]:
        with self._lock:
            out, self._backlog = self._backlog, []
            out.extend(self._poll())
            return out

    def prefetch(self) -> int:
        with self._lock:
            new = self._poll()
            self._backlog.extend(new)
            return len(new)

    def _poll(self) -> list[LiveSnapshot]:
        if self.file is None and self._gap is not None:
            if self.path is None:
                return []  # waiting for the trace path (open_live sets it)
            self._switch(self._gap)
        if self.file is None:
            try:
                snaps = self.ring.poll()
            except RingGap as g:
                if g.kind == "match":
                    raise
                self._gap = g
                if self.path is None:
                    return []
                self._switch(g)
                assert self.file is not None
                snaps = self.file.poll()
        else:
            self.ring.check_match()
            snaps = self.file.poll()
        out = []
        for s in snaps:
            if self.last_tick is not None and s.tick <= self.last_tick:
                continue
            self.last_tick = s.tick
            s.seq = self.seq
            self.seq += 1
            out.append(s)
        return out

    def _switch(self, g: RingGap) -> None:
        assert self.path is not None
        self.degraded = True
        self.gaps.append({"kind": g.kind, "commit": g.seq, "after_tick": self.last_tick, "t": self.clock(),
                          "detail": g.detail})
        self.file = GrowingTraceReader(self.path, clock=self.clock, wall_offset_s=self.wall_offset_s,
                                       skip_until_tick=self.last_tick)

    def close(self) -> None:
        self.ring.close()


# ------------------------------------------------------------------------------------------------------------------
# the feeds
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class MemEstimate:
    """What a feed step hands the loop (``StampedObservation.estimate``): the Observation, the snapshot, the ages of
    the 2 s values (``memobs.ObservationAges``), and stage timings in ms."""

    observation: Any
    snapshot: LiveSnapshot
    ages: Any
    timings_ms: dict[str, float] = field(default_factory=dict)
    age_ticks: int = 0  # end-to-end: ticks the client ran between this snapshot and the Observation being ready
    #: how ``t_capture_start`` was obtained: "wall" (the client's wall clock), "anchored" (game clock + the
    #: best-delivered tick's delay, a lower bound), "replay" (a replayed trace's exact due time)
    source_kind: str = "anchored"
    #: the delivery channel: "ring", "file", "ring>file" (the ring's file fallback), "replay"
    channel: str = "file"


class _FeedBase:
    """Shared: import every snapshot in order, build the newest one's Observation, stamp and log it."""

    def __init__(self, importer: Any, player: int, *, clock: Callable[[], float] = time.monotonic,
                 freshness: FreshnessLog | None = None, actuate_s: float = DEFAULT_ACTUATE_S,
                 mirror_latency_s: float = 0.0) -> None:
        self.importer = importer
        self.player = int(player)
        self.clock = clock
        self.freshness = freshness if freshness is not None else FreshnessLog(actuate_s=actuate_s)
        self.actuate_s = actuate_s
        self.mirror_latency_s = mirror_latency_s
        self.estimator = None  # LiveLoop books executor results into an estimator; memory needs none
        self.seq = 0
        self.last: StampedObservation | None = None
        self.since_tick: int | None = None
        self.snapshots = 0
        #: [send-verify] (engine tick, source time, our sends queued on his field) of every imported snapshot
        self.snap_log: collections.deque[tuple[int, float, int | None]] = collections.deque(maxlen=1200)

    # the source: subclasses return (new snapshots, t_source of the newest)
    def _poll(self) -> list[LiveSnapshot]:
        raise NotImplementedError

    def _t_source(self, snap: LiveSnapshot) -> float:
        raise NotImplementedError

    def _source_kind(self, snap: LiveSnapshot) -> str:
        return "replay"

    speed = 1.0
    channel = "replay"
    source_kind = "replay"

    def _now_tick(self, now: float, snap: LiveSnapshot) -> float:
        """The client's tick at wall time ``now`` (it runs in real time from the snapshot's source time)."""
        return snap.tick + (now - self._t_source(snap)) * TICKS_PER_SECOND * self.speed

    def note_results(self, results: Any) -> None:
        """Own action results from the live executor (they become ``Observation.action_results``)."""
        self.importer.note_results(results)

    def step(self, timeout: float = 5.0) -> StampedObservation:
        from bloonsim.live.memobs import ages, import_snapshot, memory_visibility
        from bloonsim.match.observation import build_observation, with_flight_paths

        deadline = self.clock() + timeout
        snaps = self._poll()
        while not snaps:
            if self.clock() > deadline:
                raise TimeoutError("no new snapshot")
            time.sleep(0.002)
            snaps = self._poll()
        newest = snaps[-1]
        t_q = self.clock()
        opp = 1 - self.player
        for s in snaps:
            import_snapshot(s, self.importer)
            # [send-verify] every imported snapshot: engine tick, source time, our sends queued on his field
            # (``live.actuate.SendLedger``: which send a wave of ours belongs to, and the queue a click met)
            try:
                q = len(self.importer.ms.sides[opp].spawner.send_queue)
            except (AttributeError, IndexError, TypeError):
                q = None
            self.snap_log.append((int(self.importer.ms.tick), float(self._t_source(s)), q))
        self.snapshots += len(snaps)
        t_p = self.clock()
        ms = self.importer.ms
        since = self.since_tick if self.since_tick is not None else max(0, ms.tick - 1)
        obs = with_flight_paths(build_observation(ms, self.importer.gd, self.player, memory_visibility(), since), ms)
        self.since_tick = obs.tick
        t_b = self.clock()
        t_src = self._t_source(newest)
        age = max(0, int(math.floor(self._now_tick(t_b, newest) - newest.tick)))
        self.source_kind = self._source_kind(newest)
        est = MemEstimate(obs, newest, ages(self.importer, self.player),
                          {"import": 1000 * (t_p - t_q), "build": 1000 * (t_b - t_p)}, age,
                          source_kind=self.source_kind, channel=self.channel)
        self.seq += 1
        st = StampedObservation(self.seq, est, t_src, newest.t_read, t_p, t_b, float(obs.time), t_q)
        self.freshness.record(st)
        self.last = st
        return st

    def slot_kwargs(self) -> dict[str, int]:
        return self.freshness.slot_kwargs()

    def decision_kwargs(self) -> dict[str, Any]:
        """``SearchConfig.react_stamp_ticks`` (actuation: decision -> input -> game, E2) and the belief's
        ``latency_s`` (the opponent half's mirror lag): ``importer.mirror_latency_s()`` when the importer has it
        and it returns a value (the net-tick hook, branch ``live-hooks``), else the value given to the feed."""
        lat = float(self.mirror_latency_s)
        fn = getattr(self.importer, "mirror_latency_s", None)
        if callable(fn):
            v = fn()
            if v is not None:
                lat = float(v)
        return {"react_stamp_ticks": int(math.ceil(self.actuate_s * TICKS_PER_SECOND - 1e-9)), "latency_s": lat}


class MemoryFeed(_FeedBase):
    """The live feed over a recorder channel: :class:`GrowingTraceReader` (file), ``ring.RingReader`` or
    :class:`FallbackReader` (ring, file fallback).

    ``t_capture_start`` (when the client produced the tick): the snapshot's wall-clock ``t_source`` when its frames
    carry one (a ring slot's ``wall_ns``, a v6 frame's: ``source_kind`` "wall", exact); otherwise estimated from the
    game clock: the tick's frame clock plus the smallest ``t_read - clock`` seen so far (the best-delivered tick
    anchors the wall clock; the client runs in real time, ES §1.4): ``source_kind`` "anchored", a lower bound of the
    delivery delay."""

    def __init__(self, reader: Any, importer: Any, player: int, **kw: Any) -> None:
        super().__init__(importer, player, clock=reader.clock, **kw)
        self.reader = reader
        self._anchor: float | None = None
        self._backlog: list[LiveSnapshot] = []
        self.source_kind = "anchored"

    @property
    def channel(self) -> str:  # type: ignore[override]
        return str(getattr(self.reader, "channel", "file"))

    def _poll(self) -> list[LiveSnapshot]:
        snaps = self.reader.poll()
        for s in snaps:
            if s.t_source == s.t_source:
                continue  # wall-clock stamped
            fr = s.frames.get(self.player) or next(iter(s.frames.values()))
            clock = float(fr.frame.get("clock", math.nan))
            if clock == clock:
                a = s.t_read - clock
                self._anchor = a if self._anchor is None else min(self._anchor, a)
                s.extra["game_clock"] = clock
        return snaps

    def _t_source(self, snap: LiveSnapshot) -> float:
        if snap.t_source == snap.t_source:
            return snap.t_source
        clock = snap.extra.get("game_clock")
        if self._anchor is None or clock is None:
            return snap.t_read
        return self._anchor + clock

    def _source_kind(self, snap: LiveSnapshot) -> str:
        return "wall" if snap.t_source == snap.t_source else "anchored"


class ReplayFeed(_FeedBase):
    """A recorded trace played in real time: snapshot of trace tick ``k`` becomes readable at ``t0 + (k - k0) /
    (60 x speed)``, optionally delivered in bursts like the recorder's file channel (``chunk_s``: the reader sees a
    burst every ``chunk_s`` seconds; 0 = every tick at once). The source time is exact, so the measured age is."""

    def __init__(self, snapshots: Iterator[LiveSnapshot], importer: Any, player: int, *, speed: float = 1.0,
                 chunk_s: float = 0.0, clock: Callable[[], float] = time.monotonic, **kw: Any) -> None:
        super().__init__(importer, player, clock=clock, **kw)
        self.it = iter(snapshots)
        self.speed = float(speed)
        self.chunk_s = float(chunk_s)
        self.t0: float | None = None
        self.k0: int | None = None
        self._next: LiveSnapshot | None = None
        self.done = False

    def _due(self, snap: LiveSnapshot) -> float:
        assert self.t0 is not None and self.k0 is not None
        return self.t0 + (snap.tick - self.k0) / (TICKS_PER_SECOND * self.speed)

    def next_due(self) -> float | None:
        """When the next snapshot becomes readable on the feed's clock (None: the trace is over); starts the replay
        clock on first use. The "as fast as possible" loop (``live.loop.TickClock``) moves its clock exactly here
        before each ``step``, so every step releases one tick."""
        if self._next is None and not self.done:
            self._next = next(self.it, None)
            if self._next is None:
                self.done = True
        if self._next is None:
            return None
        if self.t0 is None:
            self.t0, self.k0 = self.clock(), self._next.tick
        return self._due(self._next)

    def _poll(self) -> list[LiveSnapshot]:
        now = self.clock()
        if self._next is None and not self.done:
            self._next = next(self.it, None)
            if self._next is None:
                self.done = True
        if self._next is None:
            return []
        if self.t0 is None:
            self.t0, self.k0 = now, self._next.tick
        horizon = now
        if self.chunk_s > 0:  # the file channel: whole bursts, released at the end of each chunk window
            horizon = self.t0 + math.floor((now - self.t0) / self.chunk_s) * self.chunk_s
        out = []
        while self._next is not None and self._due(self._next) <= horizon:
            s = self._next
            s.t_read = now
            s.t_source = self._due(s)
            out.append(s)
            self._next = next(self.it, None)
            if self._next is None:
                self.done = True
        return out

    def _t_source(self, snap: LiveSnapshot) -> float:
        return snap.t_source


def newest_trace(root: str | Path) -> Path | None:
    """The most recently modified ``.btrace`` under ``root`` (the match the recorder is writing)."""
    files = [p for p in Path(root).rglob("*.btrace") if p.is_file()]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _file_header(path: str | Path) -> dict[str, Any] | None:
    try:
        return json.loads(trace_header_bytes(path).decode("utf-8"))
    except (OSError, ValueError):
        return None


def same_match(ring_header: dict[str, Any] | None, file_header: dict[str, Any] | None) -> bool:
    """The ring records the match of this trace file: equal ``match.index`` (and equal recorder ``pid`` when both
    headers carry one: match indices restart with every game launch)."""
    if not ring_header or not file_header:
        return False
    a, b = ring_header.get("match") or {}, file_header.get("match") or {}
    if "index" not in a or "index" not in b or int(a["index"]) != int(b["index"]):
        return False
    pa, pb = ring_header.get("pid"), file_header.get("pid")
    return pa is None or pb is None or pa == pb


def _newest_traces(root: str | Path, k: int = 6) -> list[Path]:
    files = [p for p in Path(root).rglob("*.btrace") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:k]


def _wait_trace(root: str | Path, ring_header: dict[str, Any] | None, deadline: float) -> Path:
    """The newest trace under ``root`` (with ``ring_header``: the newest one recording the ring's match)."""
    while True:
        for p in _newest_traces(root):
            if ring_header is None or same_match(ring_header, _file_header(p)):
                return p
        if time.monotonic() > deadline:
            what = f"recording ring match {(ring_header or {}).get('match')}" if ring_header else "at all"
            raise TimeoutError(f"no .btrace under {root} {what}")
        time.sleep(0.05)


class _Pump:
    """Drains a :class:`FallbackReader` into its backlog on a thread (every ``period_s``) while :func:`open_live`
    waits for the file's setup records: the ring holds about half a second of commits."""

    def __init__(self, reader: FallbackReader, period_s: float = 0.002) -> None:
        self.reader = reader
        self.period_s = period_s
        self.error: BaseException | None = None
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="ring-prefetch", daemon=True)

    def start(self) -> "_Pump":
        self._t.start()
        return self

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.reader.prefetch()
            except BaseException as e:  # noqa: BLE001 - re-raised by stop()
                self.error = e
                return
            self._stop.wait(self.period_s)

    def stop(self, raise_error: bool = True) -> None:
        self._stop.set()
        self._t.join()
        if raise_error and self.error is not None:
            raise self.error


def _wait_context(path: Path, deadline: float) -> Any:
    from bloonsim.trace import dataset as DS

    while True:
        try:
            tc = DS.open_context(path)
            if len(tc.trace.setups) >= 2 or time.monotonic() > deadline:
                return tc
        except (ValueError, OSError, KeyError):
            if time.monotonic() > deadline:
                raise
        time.sleep(0.5)


def open_live(path: str | Path | None = None, *, channel: str = "auto", ring_name: str = RING_NAME,
              wait_s: float = 120.0, trace_dir: str | Path = DEFAULT_TRACE_DIR) -> tuple[Any, Any, int]:
    """Reader, importer and our slot for the match the recorder is recording.

    ``channel``: ``"file"`` (:class:`GrowingTraceReader` on ``path``, default the newest trace under
    ``trace_dir``); ``"ring"`` (:class:`FallbackReader` over the ring ``ring_name``, waiting up to ``wait_s`` for it
    to record a match; ``path`` defaults to the trace recording the ring's match, and a ``path`` of another match is
    a ``ValueError``); ``"auto"`` (the ring when it is recording ``path``'s / the newest trace's match, else the
    file). The importer's context needs the setup records of both slots, which only the file holds:
    ``trace.dataset.open_context`` is retried until they are there (the ring is drained meanwhile on a thread), and
    the importer estimates the tick offset live (``importer.TickAligner``)."""
    from bloonsim.live.importer import Importer, LiveContext

    if channel not in CHANNELS:
        raise ValueError(f"channel {channel!r}: one of {CHANNELS}")
    deadline = time.monotonic() + wait_s
    ring: RingReader | None = None
    if channel in ("ring", "auto"):
        try:
            ring = RingReader(ring_name).open(wait_s if channel == "ring" else 0.0)
        except (FileNotFoundError, TimeoutError, RingError):
            if channel == "ring":
                raise
    reader: Any = None
    pump: _Pump | None = None
    p: Path
    if ring is not None:
        fb = FallbackReader(ring, path)
        pump = _Pump(fb).start()
        try:
            p = Path(path) if path is not None else _wait_trace(trace_dir, ring.header, deadline)
            if same_match(ring.header, _file_header(p)):
                fb.path = p
                reader = fb
            elif channel == "ring":
                raise ValueError(f"the ring records match {ring.header.get('match') if ring.header else None}, "
                                 f"{p} is another match")
            else:
                pump.stop(raise_error=False)
                pump = None
                ring.close()
        except BaseException:
            if pump is not None:
                pump.stop(raise_error=False)
            ring.close()
            raise
    if reader is None:
        p = Path(path) if path is not None else _wait_trace(trace_dir, None, deadline)
        reader = GrowingTraceReader(p)
    try:
        tc = _wait_context(p, deadline)
    finally:
        if pump is not None:
            pump.stop()
    ctx = LiveContext.from_trace_context(tc)
    ctx.offset = None  # live: estimated from the own income timer, then the round-1 alignment
    return reader, Importer(ctx), local_slot(ctx)


def local_slot(ctx: Any) -> int:
    """Our player slot: the trace context's ``local_slot``; one printed line and slot 0 when it is neither 0 nor 1."""
    if ctx.local_slot in (0, 1):
        return int(ctx.local_slot)
    print(f"the trace's local slot is {ctx.local_slot!r}, not 0 or 1: playing slot 0")
    return 0


def _status_line(st: StampedObservation, channel: str) -> str:
    o = st.observation
    est = st.estimate
    a = est.ages
    net = ""
    src = getattr(a, "net_source", None)  # live-hooks: 0 hook, 1 detected
    if src is not None:
        net = f" net {'hook' if int(src) == 0 else 'detected'}"
    return (f"tick {o.tick} round {o.round} {o.round_phase} cash {o.me.cash:.0f} income {o.me.income:.0f} "
            f"lives {o.me.lives} | opp cash {o.opponent.cash} (age {a.opponent_cash_age_ticks} t{net}) lives "
            f"{o.opponent.lives} | towers {len(o.my_board.towers or ())}/{len(o.opponent_board.towers or ())} "
            f"bloons {len(o.my_board.bloons or ())}/{len(o.opponent_board.bloons or ())} sends "
            f"{len(o.own_field_sends)} | {channel} {est.source_kind} age {est.age_ticks} t, latency "
            f"{1000 * st.latency_s:.0f} ms")


def watch(path: str | Path | None = None, *, seconds: float = 600.0, hz: float = 10.0, log: str | None = None,
          out: Callable[[str], None] = print, channel: str = "auto", ring_name: str = RING_NAME,
          trace_dir: str | Path = DEFAULT_TRACE_DIR, wait_s: float = 120.0) -> dict[str, Any]:
    """Read-only live session (docs/io/LIVE_MEMORY.md §7): follow the match the recorder is recording on
    ``channel`` (:func:`open_live`), build our Observation at ``hz`` and print a one-line summary per second (the
    channel, the source time's kind, the observation age) plus the latency log (``log``: JSON lines)."""
    reader, imp, slot = open_live(path, channel=channel, ring_name=ring_name, wait_s=wait_s, trace_dir=trace_dir)
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(path=log, every=0))
    out(f"channel {feed.channel}: {getattr(reader, 'path', None)}")
    period = 1.0 / hz
    t_end = time.monotonic() + seconds
    last_print = 0.0
    end_reason = "time"
    try:
        while time.monotonic() < t_end:
            try:
                st = feed.step(timeout=min(5.0, max(0.05, t_end - time.monotonic())))
            except TimeoutError:
                if getattr(reader, "ended", False):
                    end_reason = "match ended"
                    out("match ended (ring flag)")
                elif time.monotonic() < t_end:
                    end_reason = "no snapshot"
                    out("no new snapshot for 5 s (match over or recorder dormant?)")
                break
            except RingGap as g:  # a new match on the ring: a new importer, i.e. a new watcher
                end_reason = "new match"
                out(f"new match on the ring ({g.detail}): restart the watcher")
                break
            now = time.monotonic()
            if now - last_print >= 1.0:
                last_print = now
                out(_status_line(st, feed.channel))
            rest = period - (time.monotonic() - now)
            if rest > 0:
                time.sleep(rest)
    finally:
        feed.freshness.close()
    summary: dict[str, Any] = {
        "steps": feed.seq, "snapshots": feed.snapshots, "latency_ms": feed.freshness.summary(),
        "skipped_towers": sorted(imp.skipped_towers), "channel": feed.channel, "source_kind": feed.source_kind,
        "end": end_reason}
    if isinstance(reader, FallbackReader):
        summary.update(degraded=reader.degraded, gaps=reader.gaps,
                       ring={"commits": reader.ring.commits, "torn_retries": reader.ring.torn,
                             "bytes": reader.ring.bytes_read, "match_index": reader.ring.match_index})
        reader.close()
    return summary


def main(argv: list[str] | None = None) -> int:
    """``python -m bloonsim.live.feed watch [TRACE] [--dir DIR] [--channel auto|ring|file]`` (live, read-only) or
    ``replay TRACE`` (offline latency measurement)."""
    import argparse

    ap = argparse.ArgumentParser(description="memory feed: watch a live recorder trace or replay a recorded one")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("trace", nargs="?")
    w.add_argument("--dir", default=DEFAULT_TRACE_DIR)
    w.add_argument("--seconds", type=float, default=600.0)
    w.add_argument("--log", default=None)
    w.add_argument("--channel", choices=CHANNELS, default="auto")
    w.add_argument("--ring-name", default=RING_NAME)
    w.add_argument("--wait-s", type=float, default=120.0)
    r = sub.add_parser("replay")
    r.add_argument("trace")
    r.add_argument("--player", type=int, default=0)
    r.add_argument("--seconds", type=float, default=20.0)
    r.add_argument("--speed", type=float, default=1.0)
    r.add_argument("--chunk-s", type=float, default=0.0)
    r.add_argument("--skip-ticks", type=int, default=0)
    a = ap.parse_args(argv)
    if a.cmd == "watch":
        try:
            res = watch(a.trace, seconds=a.seconds, log=a.log, channel=a.channel, ring_name=a.ring_name,
                        trace_dir=a.dir, wait_s=a.wait_s)
        except (FileNotFoundError, TimeoutError, ValueError, RingError) as e:
            print(f"cannot watch: {e}")
            return 2
        print(json.dumps(res, indent=1, default=str))
        return 0
    print(json.dumps(run_replay(a.trace, a.player, seconds=a.seconds, speed=a.speed, chunk_s=a.chunk_s,
                                skip_ticks=a.skip_ticks), indent=1, default=str))
    return 0


def run_replay(path: str | Path, player: int, *, seconds: float = 10.0, hz: float = 10.0, speed: float = 1.0,
               chunk_s: float = 0.0, skip_ticks: int = 0) -> dict[str, Any]:
    """Play ``path`` through :class:`ReplayFeed` for ``seconds`` at ``hz`` steps per second and summarise the latency
    (``FreshnessLog.summary``) and the end-to-end observation age in ticks. ``skip_ticks``: import (without timing)
    the first trace ticks before the real-time part starts."""
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(path)
    imp = Importer(LiveContext.from_trace_context(tc))
    snaps = iter(snapshots_of(tc.trace.frames()))
    for s in snaps:
        imp.update(s)
        if s.tick >= skip_ticks:
            break
    feed = ReplayFeed(snaps, imp, player, speed=speed, chunk_s=chunk_s, freshness=FreshnessLog(every=0))
    ages_t: list[int] = []
    period = 1.0 / hz
    t_end = time.monotonic() + seconds
    nxt = time.monotonic()
    while time.monotonic() < t_end and not feed.done:
        try:
            st = feed.step(timeout=2.0)
        except TimeoutError:
            break
        ages_t.append(st.estimate.age_ticks)
        nxt += period
        rest = nxt - time.monotonic()
        if rest > 0:
            time.sleep(rest)
    sm = feed.freshness.summary()
    srt = sorted(ages_t)

    def q(p: float) -> int:
        return srt[min(len(srt) - 1, int(p * (len(srt) - 1)))] if srt else 0

    return {"steps": len(ages_t), "snapshots": feed.snapshots, "latency_ms": sm,
            "age_ticks": {"p50": q(0.5), "p90": q(0.9), "max": q(1.0)},
            "reaction_delay_ticks": feed.freshness.reaction_delay_ticks(), "decision_kwargs": feed.decision_kwargs()}


if __name__ == "__main__":
    raise SystemExit(main())
