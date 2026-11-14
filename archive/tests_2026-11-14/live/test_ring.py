"""The shared-memory ring (``bloonsim.live.ring``, docs/live/G3_PLAN_2026-10-21.md §3.3 / §4.1) and the channel
choice in ``bloonsim.live.feed``.

The ring is tested offline with the Python writer (``RingWriter``, the mirror of ``recorder.cpp``'s): a trace's
commits (one slot's frame and the metadata before it, as the recorder commits them) written into a ring and read
back give the same snapshots as the file channel (``GrowingTraceReader``) on the file, for the synthetic trace of
``test_memobs_trace.py`` and for recorded traces. Torn slots are retried; an overrun, an oversized frame and a new
match are ``RingGap``; ``FallbackReader`` continues from the file without a missing or repeated tick. Frames stamped
with the wall clock give the exact source time. ``ring replay`` feeds ``feed watch --channel ring`` end to end.

Shared-memory names are ``btdbt_<pid>_<n>`` (macOS: at most 31 characters) and are unlinked in teardown.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import struct
import sys
import threading
import time
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live import ring as R
from bloonsim.live.feed import FallbackReader, GrowingTraceReader, MemoryFeed, RecordStream, ReplayFeed, open_live
from tests.conftest import require_trace, trace_path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import test_memobs_trace as tm  # noqa: E402  (the synthetic trace: _match, _export, _sim_importer)

TRAINING = trace_path("validation/btdb_20261017_163257_park_Training_m1.btrace")
TRAINING_SHORT = trace_path("validation/btdb_20261017_162657_park_Training_m1.btrace")
MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")

_counter = itertools.count()


@pytest.fixture
def ring_name():
    name = f"btdbt_{os.getpid()}_{next(_counter)}"
    assert len(R.shm_name(name)) <= 31
    R.unlink(name)
    yield name
    R.unlink(name)


@pytest.fixture(scope="module")
def synthetic(gd, tmp_path_factory):
    """The synthetic trace (240 ticks of the headless park match, small zlib chunks) and its commits."""
    path = tm._export(tm._match(gd), tmp_path_factory.mktemp("ring") / "synthetic.btrace", 240)
    return path, list(R.iter_commits(path))


def _canon(snaps):
    """What a consumer reads from a snapshot: the tick and every slot's frame (NaN-safe through ``repr``)."""
    return [(s.tick, repr(sorted(s.frames.items()))) for s in snaps]


def _file_snaps(path):
    return GrowingTraceReader(path).poll()


def _index(path):
    return int(json.loads(R.trace_header_bytes(path))["match"]["index"])


def _writer(name, path, *, slot_bytes=64 * 1024, n_slots=32):
    w = R.RingWriter(name, slot_bytes=slot_bytes, n_slots=n_slots)
    w.begin_match(R.trace_header_bytes(path), _index(path))
    return w


def _head_chunks(src: Path, dst: Path, n_chunks: int) -> Path:
    """The header and the first ``n_chunks`` zlib chunks of a recorded trace (a recorder chunk holds whole
    commits)."""
    data = src.open("rb").read(64 << 20)
    (n,) = struct.unpack_from("<I", data, 8)
    off = 12 + n
    for _ in range(n_chunks):
        assert data[off:off + 4] == b"CHNK"
        _raw, comp = struct.unpack_from("<II", data, off + 4)
        off += 12 + comp
    dst.write_bytes(data[:off])
    return dst


# ------------------------------------------------------------------------------------------------------------------
# layout (§4.1, byte for byte)
# ------------------------------------------------------------------------------------------------------------------
def test_layout_constants_and_bytes(ring_name):
    assert (R.MAGIC, R.VERSION, R.CTRL_SIZE, R.HEADER_AREA, R.DATA_OFF, R.SLOT_HDR) == \
        (b"BTDBRNG1", 1, 64, 65_472, 65_536, 32)
    assert (R.DEFAULT_SLOTS, R.DEFAULT_SLOT_BYTES, R.DEFAULT_NAME) == (64, 1024 * 1024, "btdb_live")
    assert struct.calcsize(R.CTRL_FMT) == 48 and struct.calcsize(R.SLOT_FMT) == 32
    hdr = b'{"format":"btdb-trace","match":{"index":3}}'
    with R.RingWriter(ring_name, slot_bytes=4096, n_slots=4) as w:
        b = w.buf
        assert b[0:8] == b"BTDBRNG1"
        assert struct.unpack_from("<IIIIII", b, 8) == (1, 4096, 4, 0, 0, 0)
        assert struct.unpack_from("<Q", b, 32)[0] == 0 and struct.unpack_from("<Q", b, 40)[0] > 0
        w.begin_match(hdr, 3)
        assert struct.unpack_from("<I", b, 20)[0] == len(hdr) and bytes(b[64:64 + len(hdr)]) == hdr
        assert struct.unpack_from("<II", b, 24) == (3, R.FLAG_RECORDING)
        for j in range(6):  # wraps: commit j in slot j mod 4
            pay = bytes([j]) * (10 + j)
            w.commit(pay, j % 2, 100 + j, 5_000 + j)
            off = 65_536 + (j % 4) * 4096
            seq, ln, crc, gslot, kind, pad, tick, wall = struct.unpack_from("<QIIBBHIQ", b, off)
            assert (seq, ln, crc, gslot, kind, pad, tick, wall) == \
                (2 * j + 2, len(pay), zlib.crc32(pay), j % 2, 0, 0, 100 + j, 5_000 + j)
            assert bytes(b[off + 32:off + 32 + ln]) == pay
            assert struct.unpack_from("<Q", b, 32)[0] == j + 1  # write_seq
        w.commit(b"x" * 5000, 1, 7, 9)  # larger than a slot: an overflow marker, no payload
        off = 65_536 + (6 % 4) * 4096
        assert struct.unpack_from("<QIIBB", b, off) == (14, 5000, 0, 1, R.KIND_OVERFLOW)
        w.end_match()
        assert struct.unpack_from("<I", b, 28)[0] == R.FLAG_ENDED


def test_open_waits_for_a_recording_match(ring_name):
    with pytest.raises(FileNotFoundError):
        R.RingReader(ring_name).open(0.0)
    with R.RingWriter(ring_name, slot_bytes=4096, n_slots=4) as w:
        with pytest.raises(TimeoutError, match="no match recording"):
            R.RingReader(ring_name).open(0.05)
        w.begin_match(b'{"match":{"index":2}}', 1)  # header index != control block index: not a consistent header
        with pytest.raises(TimeoutError):
            R.RingReader(ring_name).open(0.05)
        w.begin_match(b'{"match":{"index":2}}', 2)
        rd = R.RingReader(ring_name).open(0.0)
        assert rd.match_index == 2 and rd.header == {"match": {"index": 2}} and rd.poll() == []
        w.end_match(dormant=True)
        with pytest.raises(TimeoutError, match="dormant"):
            R.RingReader(ring_name).open(0.05)
        rd.close()


# ------------------------------------------------------------------------------------------------------------------
# round trip == the file channel
# ------------------------------------------------------------------------------------------------------------------
def test_synthetic_round_trip_equals_the_file(synthetic, ring_name):
    path, commits = synthetic
    want = _file_snaps(path)
    with _writer(ring_name, path) as w:
        rd = R.RingReader(ring_name).open()
        got = []
        for k, (pay, slot, tick) in enumerate(commits):
            w.commit(pay, slot, tick, 0)
            if k % 7 == 3:
                got += rd.poll()
        got += rd.poll()
        rd.close()
    assert len(want) == 240 and _canon(got) == _canon(want)
    assert [s.seq for s in got] == list(range(len(got)))
    assert all(math.isnan(s.t_source) for s in got)  # wall_ns 0: no wall clock
    assert rd.commits == len(commits) and rd.torn == 0


@pytest.mark.parametrize("which", ["training", "mine"])
def test_recorded_round_trip_equals_the_file(which, ring_name, tmp_path):
    """A recorded trace (the recorder's own chunks; mine: its first 34 chunks, about 4000 commits) through the
    ring equals the file channel, snapshot for snapshot. Prints the per-tick reader cost of both channels."""
    src = require_trace(TRAINING if which == "training" else MINE)
    path = src if which == "training" else _head_chunks(src, tmp_path / "mine_head.btrace", 34)
    commits = list(R.iter_commits(path))
    t0 = time.perf_counter()
    want = _file_snaps(path)
    t_file = time.perf_counter() - t0
    with _writer(ring_name, path, slot_bytes=256 * 1024, n_slots=64) as w:
        rd = R.RingReader(ring_name).open()
        got, t_ring, polls = [], 0.0, 0
        for k, (pay, slot, tick) in enumerate(commits):
            w.commit(pay, slot, tick, 0)
            if k % 12 == 11:  # a poll every 6 ticks, as the loop's period
                t0 = time.perf_counter()
                got += rd.poll()
                t_ring += time.perf_counter() - t0
                polls += 1
        t0 = time.perf_counter()
        got += rd.poll()
        t_ring += time.perf_counter() - t0
        rd.close()
    assert len(got) > 500 and _canon(got) == _canon(want)
    raw = sum(len(c[0]) for c in commits)
    print(f"\n{which}: {len(got)} ticks, {len(commits)} commits, {raw / 1e6:.1f} MB raw; reader per tick: ring "
          f"{1000 * t_ring / len(got):.3f} ms (copy + crc + decode, {polls} polls), file "
          f"{1000 * t_file / len(want):.3f} ms (zlib + decode)")
    assert 1000 * t_ring / len(got) < 20.0  # loose: the number is reported, not judged


# ------------------------------------------------------------------------------------------------------------------
# torn, overrun, overflow, new match
# ------------------------------------------------------------------------------------------------------------------
def test_torn_slot_is_retried(synthetic, ring_name):
    path, commits = synthetic
    with _writer(ring_name, path, n_slots=64) as w:
        rd = R.RingReader(ring_name).open()
        got = []
        for pay, slot, tick in commits[:10]:
            w.commit(pay, slot, tick, 0)
        got += rd.poll()
        assert rd.next == 10
        # odd seq (being written)
        for pay, slot, tick in commits[10:12]:
            w.commit(pay, slot, tick, 0)
        off = w.slot_offset(10)
        struct.pack_into("<Q", w.buf, off, 21)
        got += rd.poll()
        assert rd.next == 10 and rd.torn == 1
        struct.pack_into("<Q", w.buf, off, 22)
        got += rd.poll()
        assert rd.next == 12
        # a bad crc (the payload changed under the copy)
        w.commit(*commits[12][:2], commits[12][2], 0)
        off = w.slot_offset(12) + R.SLOT_HDR + 3
        w.buf[off] ^= 0xFF
        got += rd.poll()
        assert rd.next == 12 and rd.torn == 2
        w.buf[off] ^= 0xFF
        for pay, slot, tick in commits[13:]:
            w.commit(pay, slot, tick, 0)
            if rd.next + 40 < w.write_seq:
                got += rd.poll()
        got += rd.poll()
        rd.close()
    assert _canon(got) == _canon(_file_snaps(path))


def test_overrun_falls_back_to_the_file(synthetic, ring_name):
    path, commits = synthetic
    want = _file_snaps(path)
    with _writer(ring_name, path, n_slots=16) as w:
        fb = FallbackReader(R.RingReader(ring_name).open(), path)
        got = []
        for k, (pay, slot, tick) in enumerate(commits[:31]):
            w.commit(pay, slot, tick, 0)
            if k % 10 == 9:
                got += fb.poll()
        got += fb.poll()
        assert fb.channel == "ring" and not fb.degraded and got
        last = got[-1].tick
        r2 = R.RingReader(ring_name).open()  # a reader that starts now: the writer laps it
        for pay, slot, tick in commits[31:60]:
            w.commit(pay, slot, tick, 0)
        with pytest.raises(R.RingGap) as e:
            r2.poll()
        r2.close()
        assert e.value.kind == "overrun" and e.value.seq == 0
        got += fb.poll()
        assert fb.degraded and fb.channel == "ring>file" and fb.gaps[0]["kind"] == "overrun"
        assert fb.gaps[0]["commit"] == 31 and fb.gaps[0]["after_tick"] == last
        for pay, slot, tick in commits[60:]:
            w.commit(pay, slot, tick, 0)
        got += fb.poll()
    ticks = [s.tick for s in got]
    assert ticks == [s.tick for s in want] and len(set(ticks)) == len(ticks)  # no gap, no duplicate
    assert _canon(got) == _canon(want) and [s.seq for s in got] == list(range(len(got)))
    assert fb.file is not None and fb.file.stream.frames_skipped > 0  # the ticks the ring gave are not decoded


def test_recorded_overrun_skips_whole_chunks(ring_name, tmp_path):
    """Late in a recorded match the fallback file reader does not decode the chunks the ring already delivered
    (the recorder's chunks hold whole commits): the result is still the whole file's tick list."""
    path = _head_chunks(require_trace(MINE), tmp_path / "mine_head.btrace", 34)
    commits = list(R.iter_commits(path))
    want = _file_snaps(path)
    with _writer(ring_name, path, slot_bytes=64 * 1024, n_slots=64) as w:
        fb = FallbackReader(R.RingReader(ring_name).open(), path)
        got = []
        for k, (pay, slot, tick) in enumerate(commits[:3000]):
            w.commit(pay, slot, tick, 0)
            if k % 40 == 39:
                got += fb.poll()
        for pay, slot, tick in commits[3000:3100]:  # lapped
            w.commit(pay, slot, tick, 0)
        t0 = time.perf_counter()
        got += fb.poll()
        ms = 1000 * (time.perf_counter() - t0)
        for pay, slot, tick in commits[3100:]:
            w.commit(pay, slot, tick, 0)
        got += fb.poll()
    assert fb.degraded and fb.file is not None and fb.file.chunks_skipped > 10, fb.file.chunks_skipped
    ticks = [s.tick for s in got]
    assert ticks == [s.tick for s in want] and len(set(ticks)) == len(ticks)
    assert _canon(got) == _canon(want)
    print(f"\nfallback after {fb.gaps[0]['after_tick']}: {fb.file.chunks_skipped} of {fb.file.chunks} chunks skipped, "
          f"switch poll {ms:.1f} ms")


def test_overrun_during_the_copy_and_a_file_still_growing(synthetic, ring_name, tmp_path):
    """The writer laps the reader while it copies a slot (seq changed: retried, the commits before it are
    delivered); the next poll is an overrun; the fallback file is still being written and catches up later."""
    path, commits = synthetic
    data = path.read_bytes()
    live = tmp_path / "growing.btrace"
    live.write_bytes(data[: len(data) // 3])
    want = _file_snaps(path)
    with _writer(ring_name, path, n_slots=16) as w:
        rd = R.RingReader(ring_name).open()
        fb = FallbackReader(rd, live)
        got = []
        for k, (pay, slot, tick) in enumerate(commits[:40]):
            w.commit(pay, slot, tick, 0)
            if k % 8 == 7:
                got += fb.poll()
        assert rd.next == 40
        it = iter(commits[40:])
        lapped = []

        def copy_and_lap(off, n, _orig=rd._copy):
            out = _orig(off, n)
            if not lapped and rd.next == 46:
                for _ in range(16):  # the writer laps slot 46 while it is being copied
                    pay, slot, tick = next(it)
                    w.commit(pay, slot, tick, 0)
                lapped.append(True)
            return out

        rd._copy = copy_and_lap
        for pay, slot, tick in [next(it) for _ in range(10)]:
            w.commit(pay, slot, tick, 0)
        before = len(got)
        got += fb.poll()  # commits 40-45 delivered, 46 torn
        assert rd.next == 46 and rd.torn == 1 and not fb.degraded and len(got) > before
        got += fb.poll()  # overrun -> the file (a third of it so far)
        assert fb.degraded and fb.gaps[0]["kind"] == "overrun"
        live.write_bytes(data)
        for pay, slot, tick in it:
            w.commit(pay, slot, tick, 0)
        got += fb.poll()
    ticks = [s.tick for s in got]
    assert ticks == [s.tick for s in want] and len(set(ticks)) == len(ticks)
    assert _canon(got) == _canon(want)


def test_overflow_marker_falls_back_to_the_file(synthetic, ring_name):
    path, raw_commits = synthetic
    slot_bytes = (max(len(c[0]) for c in raw_commits) + R.SLOT_HDR + 7) // 8 * 8
    # commit j carries several frames (the stream is the same; the recorder's would be one large frame)
    j, m = 20, 1
    while sum(len(c[0]) for c in raw_commits[j:j + m]) <= slot_bytes - R.SLOT_HDR:
        m += 1
    big = (b"".join(c[0] for c in raw_commits[j:j + m]), raw_commits[j + m - 1][1], raw_commits[j + m - 1][2])
    commits = raw_commits[:j] + [big] + raw_commits[j + m:]
    sizes = [len(c[0]) for c in commits]
    with _writer(ring_name, path, slot_bytes=slot_bytes, n_slots=len(commits) + 1) as w:
        assert sizes[j] > w.capacity >= max(sizes[:j])
        rd = R.RingReader(ring_name).open()
        for pay, slot, tick in commits[: j + 1]:
            w.commit(pay, slot, tick, 0)
        off = w.slot_offset(j)
        assert struct.unpack_from("<QIIBB", w.buf, off) == (2 * j + 2, sizes[j], 0, commits[j][1], R.KIND_OVERFLOW)
        first = rd.poll()  # the commits before it are delivered, the gap is raised by the next poll
        with pytest.raises(R.RingGap) as e:
            rd.poll()
        assert e.value.kind == "overflow" and e.value.seq == j and rd.next == j
        fb = FallbackReader(R.RingReader(ring_name).open(), path)
        got = fb.poll()
        for pay, slot, tick in commits[j + 1:]:
            w.commit(pay, slot, tick, 0)
        got += fb.poll()
    assert fb.degraded and fb.gaps[0]["kind"] == "overflow" and fb.gaps[0]["commit"] == j
    assert _canon(got) == _canon(_file_snaps(path))
    assert _canon(first) == _canon(got[: len(first)])


def test_new_match_is_raised_to_the_caller(synthetic, ring_name):
    path, commits = synthetic
    hdr2 = json.dumps({**json.loads(R.trace_header_bytes(path)), "match": {"index": 1}}).encode()
    with _writer(ring_name, path, n_slots=8) as w:
        fb = FallbackReader(R.RingReader(ring_name).open(), path)
        for pay, slot, tick in commits[:6]:
            w.commit(pay, slot, tick, 0)
        assert fb.poll()
        w.end_match()
        assert fb.poll() == [] and fb.ended
        w.begin_match(hdr2, 1)
        with pytest.raises(R.RingGap) as e:
            fb.poll()
        assert e.value.kind == "match" and not fb.degraded
        # degraded (on the file) still sees the new match on the control block
        fb2 = FallbackReader(R.RingReader(ring_name).open(), path)
        assert fb2.ring.match_index == 1
        for pay, slot, tick in commits[:30]:
            w.commit(pay, slot, tick, 0)
        fb2.poll()
        assert fb2.degraded
        w.begin_match(R.trace_header_bytes(path), 0)
        with pytest.raises(R.RingGap) as e:
            fb2.poll()
        assert e.value.kind == "match"


# ------------------------------------------------------------------------------------------------------------------
# source time
# ------------------------------------------------------------------------------------------------------------------
class _Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_wall_clock_gives_the_exact_frame_age(gd, synthetic, ring_name):
    """Ring slots stamped with ``wall_ns``: ``t_source`` = the newest frame's wall time on the reader's clock, and
    the feed's age = reader time - wall time exactly (fake clocks, a fixed uptime offset)."""
    path, commits = synthetic
    off_s = -5.0
    clk = _Clock(1000.25)
    m = tm._match(gd)
    _ex, imp = tm._sim_importer(gd, m)
    with _writer(ring_name, path) as w:
        rd = R.RingReader(ring_name, clock=clk, wall_offset_s=off_s).open()
        feed = MemoryFeed(rd, imp, 0)
        stamps = {}
        for k, (pay, slot, tick) in enumerate(commits[:21]):
            wall = int((1000.2 - off_s) * 1e9) - (20 - k) * 1_000_000  # the newest commit at 1000.2 s
            stamps[(slot, tick)] = wall
            w.commit(pay, slot, tick, wall)
        st = feed.step(timeout=1.0)
        snap = st.estimate.snapshot
        newest = max(stamps[(s, snap.tick)] for s in snap.frames)
        t_src = newest / 1e9 + off_s
        assert snap.t_source == t_src and st.t_capture_start == t_src and st.t_capture_end == clk.t
        assert st.latency_s == clk.t - t_src
        assert st.estimate.source_kind == "wall" and st.estimate.channel == "ring" and feed.source_kind == "wall"
        assert st.estimate.age_ticks == math.floor((clk.t - t_src) * 60)
        rd.close()


def _v6_copy(src: Path, dst: Path, wall_of) -> Path:
    """``src`` re-encoded with the v6 frame record (``round_end``, ``wall_ns`` appended, §4.2) declared in the
    header, ``wall_ns = wall_of(slot, tick)``."""
    from bloonsim.trace import format as F
    from bloonsim.trace.reader import decode_record, iter_raw_records

    hdr = json.loads(R.trace_header_bytes(src))
    old = F.schema_from_header(hdr)[F.R_FRAME]
    fields = [f for f in old.fields if f not in ("round_end", "wall_ns")] + ["round_end", "wall_ns"]
    fmt = "<BBBBIdffffIIIBQ"
    assert len(fields) == len(struct.unpack(fmt, bytes(struct.calcsize(fmt))))
    for r in hdr["records"]:
        if int(r["type"]) == F.R_FRAME:
            r["fmt"], r["fields"] = fmt, " ".join(fields)
    out = bytearray()
    with src.open("rb") as fh:
        fh.read(12 + len(R.trace_header_bytes(src)))
        for t, payload in iter_raw_records(fh):
            if t == F.R_FRAME:
                d = decode_record(t, payload, old)
                d["round_end"], d["wall_ns"] = 0, wall_of(d["slot"], d["tick"])
                payload = struct.pack(fmt, *[d[f] for f in fields])
            out += struct.pack("<HHI", t, 0, len(payload)) + payload
    js = json.dumps(hdr).encode()
    body = bytearray(b"BTDBTRC1" + struct.pack("<I", len(js)) + js)
    for i in range(0, len(out), 20000):
        part = bytes(out[i:i + 20000])
        comp = zlib.compress(part, 1)
        body += b"CHNK" + struct.pack("<II", len(part), len(comp)) + comp
    dst.write_bytes(bytes(body))
    return dst


def test_file_channel_uses_v6_wall_ns(gd, synthetic, tmp_path):
    path, _commits = synthetic
    v6 = _v6_copy(path, tmp_path / "v6.btrace", lambda s, t: 7_000_000_000 + 1_000_000 * (2 * t + s))
    snaps = GrowingTraceReader(v6, wall_offset_s=1.5).poll()
    assert [s.tick for s in snaps] == [s.tick for s in _file_snaps(path)] and len(snaps) == 240
    assert all(s.frames[0].frame["wall_ns"] > 0 and s.frames[0].frame["round_end"] == 0 for s in snaps)
    for s in snaps:
        assert s.t_source == (7_000_000_000 + 1_000_000 * (2 * s.tick + max(s.frames))) / 1e9 + 1.5
    # through the feed: wall source; the v5 file stays anchored
    m = tm._match(gd)
    _ex, imp = tm._sim_importer(gd, m)
    st = MemoryFeed(GrowingTraceReader(v6, wall_offset_s=1.5), imp, 0).step(timeout=1.0)
    assert st.estimate.source_kind == "wall" and st.t_capture_start == st.estimate.snapshot.t_source
    _ex, imp2 = tm._sim_importer(gd, tm._match(gd))
    st2 = MemoryFeed(GrowingTraceReader(path), imp2, 0).step(timeout=1.0)
    assert st2.estimate.source_kind == "anchored" and st2.estimate.channel == "file"
    assert math.isnan(st2.estimate.snapshot.t_source)


def test_record_stream_stamps_the_newest_frame_and_skips():
    """``RecordStream`` alone: the slot stamp is the fallback of a frame's own ``wall_ns``; ``skip_until_tick``
    gives no snapshot at or before it."""
    from bloonsim.trace import format as F
    from bloonsim.trace.writer import encode_record

    hdr = {"format": "btdb-trace", "version": 5, "records": F.header_records()}

    def frame(slot, tick):
        return (encode_record(F.R_FRAME, {"slot": slot, "tick": tick, "clock": tick / 60})
                + encode_record(F.R_FRAME_END, {"slot": slot, "tick": tick}))

    rs = RecordStream(hdr, wall_offset_s=0.0)
    out = []
    for t in (5, 6, 7):
        out += rs.feed(frame(0, t), 1.0, wall_ns=t * 10**9)
        out += rs.feed(frame(1, t), 2.0, wall_ns=t * 10**9 + 500)
    assert [(s.tick, s.t_read, s.t_source) for s in out] == [(t, 2.0, (t * 10**9 + 500) / 1e9) for t in (5, 6, 7)]
    rs2 = RecordStream(hdr, skip_until_tick=6)
    out2 = []
    for t in (5, 6, 7, 8):
        out2 += rs2.feed(frame(0, t) + frame(1, t), 0.0)
    assert [s.tick for s in out2] == [7, 8] and rs2.frames_skipped == 4


def test_decision_kwargs_prefers_the_importer_latency():
    def feed(importer, given=0.3):
        return ReplayFeed(iter(()), importer, 0, mirror_latency_s=given)

    assert feed(SimpleNamespace(mirror_latency_s=lambda: 0.12)).decision_kwargs()["latency_s"] == 0.12
    assert feed(SimpleNamespace(mirror_latency_s=lambda: None)).decision_kwargs()["latency_s"] == 0.3
    assert feed(SimpleNamespace()).decision_kwargs() == {"react_stamp_ticks": 11, "latency_s": 0.3}


def test_uptime_to_monotonic_pairs_the_clocks():
    off = R.uptime_to_monotonic()
    assert abs(R.uptime_ns() / 1e9 + off - time.monotonic()) < 0.01


# ------------------------------------------------------------------------------------------------------------------
# channel choice, replay -> watch end to end
# ------------------------------------------------------------------------------------------------------------------
def test_open_live_channel_choice(ring_name, tmp_path):
    src = require_trace(TRAINING_SHORT)
    reader, _imp, slot = open_live(src, channel="auto", ring_name=ring_name, wait_s=5.0)
    assert isinstance(reader, GrowingTraceReader) and slot == 0  # no ring: the file
    commits = list(R.iter_commits(src))
    with _writer(ring_name, src, slot_bytes=16 * 1024, n_slots=len(commits) + 8) as w:
        for pay, s, tick in commits[:20]:
            w.commit(pay, s, tick, R.uptime_ns())
        reader, imp, slot = open_live(src, channel="auto", ring_name=ring_name, wait_s=5.0)
        assert isinstance(reader, FallbackReader) and reader.channel == "ring" and reader.path == src
        got = reader.poll()  # the prefetched commits come first
        assert reader.ring.next == 20 and got
        for pay, s, tick in commits[20:]:
            w.commit(pay, s, tick, R.uptime_ns())
        got += reader.poll()
        assert _canon(got) == _canon(_file_snaps(src)) and not reader.degraded
        assert all(not math.isnan(x.t_source) for x in got)
        reader.close()
        # the ring records another match: auto takes the file, ring refuses
        other = json.dumps({**json.loads(R.trace_header_bytes(src)), "match": {"index": 9}}).encode()
        w.begin_match(other, 9)
        reader, _imp, _slot = open_live(src, channel="auto", ring_name=ring_name, wait_s=5.0)
        assert isinstance(reader, GrowingTraceReader)
        with pytest.raises(ValueError, match="another match"):
            open_live(src, channel="ring", ring_name=ring_name, wait_s=1.0)
        # no path: the trace recording the ring's match is found under the directory
        d = tmp_path / "traces"
        (d / "validation").mkdir(parents=True)
        (d / "validation" / src.name).write_bytes(src.read_bytes())
        w.begin_match(R.trace_header_bytes(src), _index(src))
        reader, _imp, _slot = open_live(None, channel="ring", ring_name=ring_name, wait_s=5.0, trace_dir=d)
        assert isinstance(reader, FallbackReader) and reader.path == d / "validation" / src.name
        reader.close()
    with pytest.raises(ValueError):
        open_live(src, channel="pipe")


def test_ring_replay_is_read_by_watch(ring_name, capsys):
    """``python -m bloonsim.live.ring replay`` (2 s of the Training trace at speed 10) while ``watch --channel
    ring`` follows it: the watcher reads the ring (not degraded), its lines say ``ring wall``, and it stops on the
    ring's match-ended flag; ``ring info`` prints the control block."""
    src = require_trace(TRAINING)
    rep: dict = {}

    def run_replay():
        time.sleep(0.2)  # the watcher waits for the ring
        rep.update(R.replay(src, name=ring_name, speed=10.0, slot_bytes=16 * 1024, n_slots=2048, seconds=2.0,
                            keep=True, out=lambda s: None))

    th = threading.Thread(target=run_replay, daemon=True)
    th.start()
    from bloonsim.live.feed import watch

    lines: list[str] = []
    res = watch(src, channel="ring", ring_name=ring_name, seconds=4.0, hz=10.0, out=lines.append, wait_s=10.0)
    th.join(10.0)
    assert rep["commits"] > 1000 and rep["overflows"] == 0
    assert res["channel"] == "ring" and not res["degraded"] and res["source_kind"] == "wall", res
    assert res["end"] == "match ended" and res["snapshots"] > 400, res
    assert res["ring"]["commits"] == rep["commits"]
    assert lines[0].startswith("channel ring") and any("| ring wall age" in s for s in lines[1:]), lines
    capsys.readouterr()
    assert R.main(["info", "--name", ring_name]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["write_seq"] == rep["commits"] and "ended" in info["flag_names"]
    assert info["match"]["index"] == _index(src) and info["newest"]["kind"] == 0
