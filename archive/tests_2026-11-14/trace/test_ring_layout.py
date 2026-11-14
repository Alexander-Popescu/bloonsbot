"""The recorder's shared-memory ring (``tools/trace/recorder.cpp``) follows the layout of
docs/live/G3_PLAN_2026-10-21.md section 4.1 to the byte (offline: the constants and struct members are parsed from the
C++ source), and ``launch_traced.py --ring`` passes the segment name the recorder accepts."""

from __future__ import annotations

import importlib.util
import re
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECORDER = ROOT / "tools" / "trace" / "recorder.cpp"
LAUNCH = ROOT / "tools" / "trace" / "launch_traced.py"

#: section 4.1, verbatim
PLAN_CTRL_FMT = "<8sIIIIIIQQ"  # + 16 pad bytes = 64
PLAN_SLOT_FMT = "<QIIBBHIQ"  # 32 bytes
PLAN = {"kRingMagic": b"BTDBRNG1", "kRingVersion": 1, "kRingCtrlSize": 64, "kRingHeaderArea": 65472,
        "kRingDataOff": 65536, "kRingSlotHdr": 32, "kRingDefaultSlots": 64, "kRingDefaultSlotKB": 1024,
        "kRingFlagRecording": 1, "kRingFlagEnded": 2, "kRingFlagDormant": 4, "kRingKindFrame": 0,
        "kRingKindOverflow": 1}
_CTYPES = {"uint64_t": "Q", "uint32_t": "I", "uint16_t": "H", "uint8_t": "B", "char": "s"}


def cpp_ring_constants(src: str | None = None) -> dict[str, int | bytes]:
    """``constexpr`` ring constants of recorder.cpp (ints; the magic as bytes)."""
    src = src if src is not None else RECORDER.read_text(encoding="utf-8")
    out: dict[str, int | bytes] = {}
    m = re.search(r'constexpr char kRingMagic\[9\] = "(\w{8})";', src)
    assert m, "kRingMagic"
    out["kRingMagic"] = m.group(1).encode()
    for name, val in re.findall(r"constexpr (?:uint32_t|uint8_t) (kRing\w+) = ([^;]+);", src):
        v = val.strip()
        sh = re.fullmatch(r"(\d+)u << (\d+)", v)
        out[name] = (int(sh.group(1)) << int(sh.group(2))) if sh else int(v, 0)
    return out


def cpp_struct_fmt(name: str, src: str | None = None) -> str:
    """The struct format of a recorder.cpp struct from its member list (arrays: ``char x[n]`` -> ``ns``, other
    arrays -> ``nx`` padding)."""
    src = src if src is not None else RECORDER.read_text(encoding="utf-8")
    m = re.search(r"struct " + name + r" \{(.*?)\n\};", src, re.S)
    assert m, name
    fmt = "<"
    for typ, member, n in re.findall(r"^\s*(\w+) (\w+)(?:\[(\d+)\])?;", m.group(1), re.M):
        if n:
            fmt += f"{n}s" if typ == "char" else f"{n}x"
        else:
            fmt += _CTYPES[typ]
    return fmt


def test_ring_constants_equal_the_plan():
    cpp = cpp_ring_constants()
    # kRingNoSlot (0xff): the game_slot of begin_match's commit (match + note records, no frame); not in the plan
    assert {k: v for k, v in cpp.items() if k != "kRingNoSlot"} == PLAN and cpp["kRingNoSlot"] == 0xFF
    c = PLAN
    assert c["kRingCtrlSize"] + c["kRingHeaderArea"] == c["kRingDataOff"]
    assert c["kRingDefaultSlots"] * c["kRingDefaultSlotKB"] * 1024 == 64 << 20  # 64 MiB of slots (section 7 Q8)


def test_ring_structs_equal_the_plan():
    ctrl = cpp_struct_fmt("RingCtrl")
    slot = cpp_struct_fmt("RingSlot")
    assert ctrl == PLAN_CTRL_FMT + "16x" and struct.calcsize(ctrl) == PLAN["kRingCtrlSize"]
    assert slot == PLAN_SLOT_FMT and struct.calcsize(slot) == PLAN["kRingSlotHdr"]
    src = RECORDER.read_text(encoding="utf-8")
    # the compiler checks the same layout (static_assert on sizes and every offset)
    assert 'static_assert(sizeof(RingCtrl) == kRingCtrlSize' in src and 'static_assert(sizeof(RingSlot) == kRingSlotHdr' in src
    for member, off in (("version", 8), ("slot_bytes", 12), ("n_slots", 16), ("header_len", 20), ("match_index", 24),
                        ("flags", 28), ("write_seq", 32), ("wall_ns_open", 40), ("pad", 48)):
        assert f"offsetof(RingCtrl, {member}) == {off}" in src, member
    for member, off in (("len", 8), ("crc", 12), ("game_slot", 16), ("kind", 17), ("pad", 18), ("tick", 20),
                        ("wall_ns", 24)):
        assert f"offsetof(RingSlot, {member}) == {off}" in src, member


def test_ring_commit_protocol_in_the_source():
    """Commit j: seq 2j+1, payload + crc32, seq 2j+2, then write_seq j+1 (release stores); the magic is stored last
    at open; the ring writes the same g_frame bytes as the file channel, from commit_frame."""
    src = RECORDER.read_text(encoding="utf-8")
    body = src[src.index("void ring_commit("): src.index("void ring_end_match(")]
    order = [body.index(s) for s in ("__atomic_store_n(&s->seq, 2 * j + 1, __ATOMIC_RELEASE);",
                                     "crc32(0L,", "__atomic_store_n(&s->seq, 2 * j + 2, __ATOMIC_RELEASE);",
                                     "__atomic_store_n(&ring_ctrl()->write_seq, j + 1, __ATOMIC_RELEASE);")]
    assert order == sorted(order)
    assert "j % g_ring.n_slots" in body and "kRingKindOverflow" in body
    assert "lock" not in body and "new " not in body and "malloc" not in body  # never blocks, never allocates
    opened = src[src.index("void ring_open()"): src.index("void ring_begin_match(")]
    assert opened.rindex("__ATOMIC_RELEASE);  // last") > opened.index("c->wall_ns_open")
    assert "shm_unlink(shm.c_str());" in opened and "O_CREAT | O_RDWR, 0600" in opened
    commit = src[src.index("void commit_frame("): src.index("void note(")]
    assert commit.index("ring_commit(g_frame,") < commit.index("g_out.pending.append(g_frame);")
    begin = src[src.index("void ring_begin_match("): src.index("void ring_commit(")]
    # flag cleared first, then the header, then match_index / write_seq, then the flag (what the reader assumes)
    steps = [begin.index(s) for s in ("__atomic_store_n(&c->flags, 0u, __ATOMIC_RELEASE);", "memcpy(g_ring.base + kRingCtrlSize",
                                      "__atomic_store_n(&c->match_index, match_index", "__atomic_store_n(&c->write_seq, 0ull",
                                      "__atomic_store_n(&c->flags, kRingFlagRecording")]
    assert steps == sorted(steps)
    # payload capacity = slot_bytes - 32; ring_end_match clears the recording flag (stores ended / dormant bits only)
    assert "n > g_ring.slot_bytes - kRingSlotHdr" in body
    end = src[src.index("void ring_end_match("): src.index("void ring_close(")]
    assert "__atomic_store_n(&ring_ctrl()->flags, flags, __ATOMIC_RELEASE);" in end
    assert "ring_end_match(kRingFlagRecording" not in src
    assert "ring_end_match(kRingFlagEnded | kRingFlagDormant);" in src and "ring_end_match(kRingFlagEnded);" in src


def test_ring_constants_equal_bloonsim_live_ring():
    """The C++ writer and the Python reader (``bloonsim.live.ring``, branch live-ring) agree on every constant, both
    struct formats, the flag bits, the slot kinds, the control-block field offsets and the default name."""
    from bloonsim.live import ring as R

    cpp = cpp_ring_constants()
    assert cpp["kRingMagic"] == R.MAGIC and cpp["kRingVersion"] == R.VERSION
    assert cpp["kRingCtrlSize"] == R.CTRL_SIZE and cpp["kRingHeaderArea"] == R.HEADER_AREA
    assert cpp["kRingDataOff"] == R.DATA_OFF == R.HEADER_OFF + R.HEADER_AREA and cpp["kRingSlotHdr"] == R.SLOT_HDR
    assert cpp["kRingDefaultSlots"] == R.DEFAULT_SLOTS
    assert cpp["kRingDefaultSlotKB"] * 1024 == R.DEFAULT_SLOT_BYTES
    assert (cpp["kRingFlagRecording"], cpp["kRingFlagEnded"], cpp["kRingFlagDormant"]) == (
        R.FLAG_RECORDING, R.FLAG_ENDED, R.FLAG_DORMANT)
    assert (cpp["kRingKindFrame"], cpp["kRingKindOverflow"]) == (R.KIND_FRAME, R.KIND_OVERFLOW)
    assert cpp_struct_fmt("RingCtrl") == R.CTRL_FMT + "16x" and cpp_struct_fmt("RingSlot") == R.SLOT_FMT
    src = RECORDER.read_text(encoding="utf-8")
    for member, off in (("version", R.OFF_VERSION), ("slot_bytes", R.OFF_SLOT_BYTES), ("n_slots", R.OFF_N_SLOTS),
                        ("header_len", R.OFF_HEADER_LEN), ("match_index", R.OFF_MATCH_INDEX), ("flags", R.OFF_FLAGS),
                        ("write_seq", R.OFF_WRITE_SEQ), ("wall_ns_open", R.OFF_WALL_NS_OPEN)):
        assert f"offsetof(RingCtrl, {member}) == {off}" in src, member
    assert R.OFF_MAGIC == 0
    # the default segment name: reader, recorder (ring_open) and launch_traced.py
    assert R.DEFAULT_NAME == _launch().DEFAULT_RING and f'"{R.DEFAULT_NAME}"' in src
    # the header's match.index is the control block's match_index (both g_match.index), as RingReader.open checks
    assert '",\\"match\\":{\\"index\\":" + std::to_string(g_match.index)' in src
    assert "ring_begin_match(js, g_match.index);" in src


def _launch():
    spec = importlib.util.spec_from_file_location("launch_traced", LAUNCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_launch_traced_ring_option():
    lt = _launch()
    assert lt.DEFAULT_RING == "btdb_live"
    assert lt.ring_env("btdb_live") == "btdb_live" and lt.ring_env("/btdbt_1") == "btdbt_1"
    assert lt.ring_env("off") == "off"
    for bad in ("", "/", "a/b", "x" * 31):
        with pytest.raises(ValueError):
            lt.ring_env(bad)
    assert lt.ring_env("x" * 30) == "x" * 30
    # an invalid name is refused before anything is launched
    assert lt.main(["--ring", "a/b"]) == 2
    src = LAUNCH.read_text(encoding="utf-8")
    assert 'env["BTDB_TRACE_RING"] = ring' in src
