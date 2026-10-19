"""Live feeds: snapshots from the recorder -> imported state -> Observation, with the screen loop's interface.  [IO]

Channel (today): the recorder only writes files. :class:`GrowingTraceReader` reads the growing ``.btrace`` of the
current match incrementally: it waits for the header, then decodes every *complete* zlib chunk past its offset (a
chunk being written is left for the next poll), feeds the records through ``trace.reader.FrameAssembler`` and groups
the frames of both slots by tick. The recorder flushes a chunk when 1 MiB is pending or 1 s passed (its writer thread
waits on a 500 ms condition), so a tick reaches the reader 0.5-1.5 s after the client computed it: the recorder gap
"low-latency live channel" (``memstate.RECORDER_GAPS``) specifies the shared-memory ring that removes this.

* :class:`MemoryFeed`: the live feed over a :class:`GrowingTraceReader` (never touches the client: it only reads a
  file the recorder writes).
* :class:`ReplayFeed`: a recorded trace played in real time (tick ``k`` is released ``k / 60`` s after the start,
  scaled by ``speed``), for offline tests of the whole live stack without the client.

Both offer what ``screen.live.ObservationPipeline`` offers a ``LiveLoop``: ``step() -> StampedObservation`` (the
monotonic timestamps ``t_capture_start`` = when the client produced the tick, ``t_capture_end`` / ``t_dequeued`` =
when the reader got it, ``t_perceived`` = imported, ``t_built`` = Observation ready), a ``FreshnessLog`` that
records every step (``stages_ms``: capture = delivery delay, perceive = import, build = Observation),
``slot_kwargs()`` (``{"reaction_delay_ticks": n}``) and ``decision_kwargs()`` (``react_stamp_ticks``, ``latency_s``).
"""

from __future__ import annotations

import math
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from bloonsim.live.memstate import LiveSnapshot
from bloonsim.screen.live import TICKS_PER_SECOND, FreshnessLog, StampedObservation
from bloonsim.trace import format as F

#: E2 measurement (docs/io): click -> verified Observation, the actuation part of the reaction
DEFAULT_ACTUATE_S = 0.171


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


class GrowingTraceReader:
    """Reads a ``.btrace`` that the recorder is still writing (complete chunks only). ``poll()`` returns the new
    snapshots (tick order) with ``t_read`` = the monotonic time of the poll that decoded them."""

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.path = Path(path)
        self.clock = clock
        self.header: dict[str, Any] | None = None
        self.schemas: dict[int, F.Schema] = {}
        self._structs: dict[int, struct.Struct] = {}
        self.offset = 0
        self.buf = b""
        self.records: list[tuple[int, dict[str, Any]]] = []  # metadata records (match, typenames, setup, ...)
        self.seq = 0
        self._fa: Any = None
        self._grp = TickGrouper()
        self.bytes_read = 0
        self.chunks = 0

    def _read_header(self, fh: Any) -> bool:
        import json

        head = fh.read(12)
        if len(head) < 12 or head[:8] != F.MAGIC:
            return False
        (n,) = struct.unpack("<I", head[8:12])
        js = fh.read(n)
        if len(js) < n:
            return False
        from bloonsim.trace.reader import FrameAssembler

        self.header = json.loads(js.decode("utf-8"))
        self.schemas = F.schema_from_header(self.header)
        for t, s in F.SCHEMAS.items():
            self.schemas.setdefault(t, s)
        self._structs = {t: struct.Struct(s.fmt) for t, s in self.schemas.items()}
        self._fa = FrameAssembler(aircraft=F.R_AIRCRAFT in F.schema_from_header(self.header))
        self.offset = 12 + n
        return True

    def poll(self) -> list[LiveSnapshot]:
        from bloonsim.trace.reader import decode_record

        if not self.path.exists():
            return []
        out: list[LiveSnapshot] = []
        with self.path.open("rb") as fh:
            if self.header is None:
                if not self._read_header(fh):
                    return []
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
                t_read = self.clock()
                buf = self.buf + data
                off, n = 0, len(buf)
                while off + 8 <= n:
                    t, _z, ln = struct.unpack_from("<HHI", buf, off)
                    if off + 8 + ln > n:
                        break
                    payload = buf[off + 8: off + 8 + ln]
                    off += 8 + ln
                    if t not in self.schemas:
                        continue
                    d = decode_record(t, payload, self.schemas[t], self._structs[t])
                    if t in (F.R_MATCH, F.R_TYPENAMES, F.R_CLASS, F.R_NOTE, F.R_SETUP):
                        self.records.append((t, d))
                        continue
                    fr = self._fa.feed(t, d)
                    if fr is not None:
                        for tick, by_slot in self._grp.feed(fr):
                            out.append(LiveSnapshot(tick=int(tick), frames=by_slot, t_read=t_read, seq=self.seq))
                            self.seq += 1
                self.buf = buf[off:]
        return out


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

    # the source: subclasses return (new snapshots, t_source of the newest)
    def _poll(self) -> list[LiveSnapshot]:
        raise NotImplementedError

    def _t_source(self, snap: LiveSnapshot) -> float:
        raise NotImplementedError

    speed = 1.0

    def _now_tick(self, now: float, snap: LiveSnapshot) -> float:
        """The client's tick at wall time ``now`` (it runs in real time from the snapshot's source time)."""
        return snap.tick + (now - self._t_source(snap)) * TICKS_PER_SECOND * self.speed

    def note_results(self, results: Any) -> None:
        """Own action results from the live executor (they become ``Observation.action_results``)."""
        self.importer.note_results(results)

    def step(self, timeout: float = 5.0) -> StampedObservation:
        from bloonsim.live.memobs import ages, import_snapshot, memory_visibility
        from bloonsim.match.observation import build_observation

        deadline = self.clock() + timeout
        snaps = self._poll()
        while not snaps:
            if self.clock() > deadline:
                raise TimeoutError("no new snapshot")
            time.sleep(0.002)
            snaps = self._poll()
        newest = snaps[-1]
        t_q = self.clock()
        for s in snaps:
            import_snapshot(s, self.importer)
        self.snapshots += len(snaps)
        t_p = self.clock()
        ms = self.importer.ms
        since = self.since_tick if self.since_tick is not None else max(0, ms.tick - 1)
        obs = build_observation(ms, self.importer.gd, self.player, memory_visibility(), since)
        self.since_tick = obs.tick
        t_b = self.clock()
        t_src = self._t_source(newest)
        age = max(0, int(math.floor(self._now_tick(t_b, newest) - newest.tick)))
        est = MemEstimate(obs, newest, ages(self.importer, self.player),
                          {"import": 1000 * (t_p - t_q), "build": 1000 * (t_b - t_p)}, age)
        self.seq += 1
        st = StampedObservation(self.seq, est, t_src, newest.t_read, t_p, t_b, float(obs.time), t_q)
        self.freshness.record(st)
        self.last = st
        return st

    def slot_kwargs(self) -> dict[str, int]:
        return self.freshness.slot_kwargs()

    def decision_kwargs(self) -> dict[str, Any]:
        """``SearchConfig.react_stamp_ticks`` (actuation: decision -> input -> game, E2) and the belief's
        ``latency_s`` (the opponent half's mirror lag; needs the net-tick hook to be measured, else the value given
        to the feed)."""
        return {"react_stamp_ticks": int(math.ceil(self.actuate_s * TICKS_PER_SECOND - 1e-9)),
                "latency_s": float(self.mirror_latency_s)}


class MemoryFeed(_FeedBase):
    """The live feed over the recorder's growing trace file (:class:`GrowingTraceReader`).

    ``t_capture_start`` (when the client produced the tick) is estimated from the game clock: the tick's frame clock
    plus the smallest ``t_read - clock`` seen so far (the best-delivered tick anchors the wall clock; the client runs
    in real time, ES §1.4). The recorder gap "wall-clock stamp per frame" would make it exact."""

    def __init__(self, reader: GrowingTraceReader, importer: Any, player: int, **kw: Any) -> None:
        super().__init__(importer, player, clock=reader.clock, **kw)
        self.reader = reader
        self._anchor: float | None = None
        self._backlog: list[LiveSnapshot] = []

    def _poll(self) -> list[LiveSnapshot]:
        snaps = self.reader.poll()
        for s in snaps:
            fr = s.frames.get(self.player) or next(iter(s.frames.values()))
            clock = float(fr.frame.get("clock", math.nan))
            if clock == clock:
                a = s.t_read - clock
                self._anchor = a if self._anchor is None else min(self._anchor, a)
                s.t_source = clock
        return snaps

    def _t_source(self, snap: LiveSnapshot) -> float:
        if self._anchor is None or snap.t_source != snap.t_source:
            return snap.t_read
        return self._anchor + snap.t_source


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


def open_live(path: str | Path, *, wait_s: float = 120.0) -> tuple[GrowingTraceReader, Any, int]:
    """Reader, importer and our slot for a trace the recorder is writing: waits until the setup records of both
    slots are in the file (``trace.dataset.open_context`` then gives the config), and lets the importer estimate the
    tick offset live (``importer.TickAligner``)."""
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.trace import dataset as DS

    deadline = time.monotonic() + wait_s
    while True:
        try:
            tc = DS.open_context(path)
            if len(tc.trace.setups) >= 2 or time.monotonic() > deadline:
                break
        except (ValueError, OSError, KeyError):
            if time.monotonic() > deadline:
                raise
        time.sleep(0.5)
    ctx = LiveContext.from_trace_context(tc)
    ctx.offset = None  # live: estimated from the own income timer, then the round-1 alignment
    slot = ctx.local_slot if ctx.local_slot in (0, 1) else 0
    return GrowingTraceReader(path), Importer(ctx), slot


def watch(path: str | Path, *, seconds: float = 600.0, hz: float = 10.0, log: str | None = None,
          out: Callable[[str], None] = print) -> dict[str, Any]:
    """Read-only live session (docs/io/LIVE_MEMORY.md §7): follow the trace the recorder is writing, build our
    Observation at ``hz`` and print a one-line summary per second plus the latency log (``log``: JSON lines)."""
    reader, imp, slot = open_live(path)
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(path=log, every=0))
    period = 1.0 / hz
    t_end = time.monotonic() + seconds
    last_print = 0.0
    while time.monotonic() < t_end:
        try:
            st = feed.step(timeout=5.0)
        except TimeoutError:
            out("no new snapshot for 5 s (match over or recorder dormant?)")
            break
        o = st.observation
        now = time.monotonic()
        if now - last_print >= 1.0:
            last_print = now
            a = st.estimate.ages
            out(f"tick {o.tick} round {o.round} {o.round_phase} cash {o.me.cash:.0f} income {o.me.income:.0f} "
                f"lives {o.me.lives} | opp cash {o.opponent.cash} (age {a.opponent_cash_age_ticks} t) lives "
                f"{o.opponent.lives} | towers {len(o.my_board.towers or ())}/{len(o.opponent_board.towers or ())} "
                f"bloons {len(o.my_board.bloons or ())}/{len(o.opponent_board.bloons or ())} sends "
                f"{len(o.own_field_sends)} | age {st.estimate.age_ticks} t, latency {1000 * st.latency_s:.0f} ms")
        rest = period - (time.monotonic() - now)
        if rest > 0:
            time.sleep(rest)
    feed.freshness.close()
    return {"steps": feed.seq, "snapshots": feed.snapshots, "latency_ms": feed.freshness.summary(),
            "skipped_towers": sorted(imp.skipped_towers)}


def main(argv: list[str] | None = None) -> int:
    """``python -m bloonsim.live.feed watch [TRACE | --dir DIR]`` (live, read-only) or ``replay TRACE`` (offline
    latency measurement)."""
    import argparse
    import json

    ap = argparse.ArgumentParser(description="memory feed: watch a live recorder trace or replay a recorded one")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("trace", nargs="?")
    w.add_argument("--dir", default="game_data/traces")
    w.add_argument("--seconds", type=float, default=600.0)
    w.add_argument("--log", default=None)
    r = sub.add_parser("replay")
    r.add_argument("trace")
    r.add_argument("--player", type=int, default=0)
    r.add_argument("--seconds", type=float, default=20.0)
    r.add_argument("--speed", type=float, default=1.0)
    r.add_argument("--chunk-s", type=float, default=0.0)
    r.add_argument("--skip-ticks", type=int, default=0)
    a = ap.parse_args(argv)
    if a.cmd == "watch":
        path = a.trace or newest_trace(a.dir)
        if path is None:
            print(f"no .btrace under {a.dir}")
            return 2
        print(f"watching {path}")
        print(json.dumps(watch(path, seconds=a.seconds, log=a.log), indent=1, default=str))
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
