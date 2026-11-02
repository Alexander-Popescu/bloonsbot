"""Branch btv-inproc: in-process input of the Battles TV auto-recorder (``bloonsim.btv.inproc`` + the recorder dylib's
``input`` feature; design docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md 1g). Offline: no game. The segment layout
is pinned against recorder.cpp's ``static_assert`` offsets, the drain's safety rules against its source (main run
loop timer, the dormant refusal, the stale and rate caps, no system event API), and the Python producer runs against
``InputDrain`` (the Python mirror of the dylib's drain) through a real shared-memory segment and a plain buffer."""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path

import pytest

from bloonsim.btv import inproc as I
from bloonsim.screen.backends import KEYCODES
from tests.conftest import game_data_path

ROOT = Path(__file__).resolve().parents[2]
RECORDER = ROOT / "tools" / "trace" / "recorder.cpp"
BINARY = game_data_path("bin/BTDB-Steam")


def _src() -> str:
    return RECORDER.read_text(encoding="utf-8")


def _fn(src: str, start: str, end: str) -> str:
    return src[src.index(start):src.index(end, src.index(start))]


# ---- layout: Python == recorder.cpp ------------------------------------------------------------------------------
def test_segment_layout_matches_recorder_static_asserts():
    src = _src()
    seg = {m.group(1): int(m.group(2)) for m in re.finditer(r"offsetof\(InpSeg, (\w+)\) == (\d+)", src)}
    assert seg == {"version": I.OFF_VERSION, "size": I.OFF_SIZE, "cmd_seq": I.OFF_CMD_SEQ, "done_seq": I.OFF_DONE_SEQ,
                   "flags": I.OFF_FLAGS, "last_error": I.OFF_LAST_ERROR, "last_err_seq": I.OFF_LAST_ERR_SEQ,
                   "heartbeat_wall_ns": I.OFF_HEARTBEAT, "pid": I.OFF_PID, "n_slots": I.OFF_N_SLOTS,
                   "cmds": I.OFF_CMDS}
    cmd = {m.group(1): int(m.group(2)) for m in re.finditer(r"offsetof\(InpCmd, (\w+)\) == (\d+)", src)}
    assert cmd == {"seq": I.C_SEQ, "kind": I.C_KIND, "button": I.C_BUTTON, "x": I.C_X, "y": I.C_Y,
                   "keycode": I.C_KEYCODE, "hold_ms": I.C_HOLD_MS, "chars": I.C_CHARS, "issued_wall_ns": I.C_ISSUED,
                   "result": I.C_RESULT, "crc": I.C_CRC}
    assert re.search(r"sizeof\(InpCmd\) == (\d+)", src).group(1) == str(I.CMD_SIZE)
    assert re.search(r"sizeof\(InpSeg\) == (\d+)", src).group(1) == str(I.SEGMENT_END)
    assert re.search(r"char chars\[(\d+)\];", src).group(1) == str(I.CHARS_LEN)
    consts = dict(re.findall(r"constexpr \w+ (kInp[\w\[\]]+) = ([^;]+);", src))
    assert consts["kInpMagic[9]"] == '"BTDBINP1"' and I.MAGIC == b"BTDBINP1"
    assert int(consts["kInpVersion"]) == I.VERSION and int(consts["kInpSize"]) == I.SIZE
    assert int(consts["kInpSlots"]) == I.N_SLOTS and int(consts["kInpMaxPerTick"]) == I.MAX_PER_TICK == 20
    assert int(consts["kInpMaxHoldMs"]) == I.MAX_HOLD_MS and int(consts["kInpTornTicks"]) == I.TORN_TICKS
    assert consts["kInpStaleNs"] == "2000000000ull" and I.STALE_S == 2.0 and consts["kInpTickS"] == "0.01"
    assert int(consts["kInpPending"].rstrip("u"), 16) == I.PENDING
    bits = {k: 1 << int(v.split("<<")[1]) for k, v in consts.items() if "<<" in v}
    assert (bits["kInpFlagActive"], bits["kInpFlagDormant"], bits["kInpFlagMainThread"]) == \
        (I.FLAG_ACTIVE, I.FLAG_DORMANT, I.FLAG_MAIN_THREAD)
    enum = dict((k, int(v)) for k, v in re.findall(r"^\s+(kInp\w+) = (\d+),", src, re.M))
    assert {k: enum[k] for k in ("kInpMove", "kInpDown", "kInpUp", "kInpClick", "kInpDragMove", "kInpKeyDown",
                                 "kInpKeyUp", "kInpKey")} == {
        "kInpMove": I.MOVE, "kInpDown": I.DOWN, "kInpUp": I.UP, "kInpClick": I.CLICK, "kInpDragMove": I.DRAG_MOVE,
        "kInpKeyDown": I.KEY_DOWN, "kInpKeyUp": I.KEY_UP, "kInpKey": I.KEY}
    assert {k: enum[k] for k in ("kInpOk", "kInpStale", "kInpDormant", "kInpNoWindow", "kInpBadKind",
                                 "kInpCorrupt")} == {
        "kInpOk": I.OK, "kInpStale": I.STALE, "kInpDormant": I.DORMANT, "kInpNoWindow": I.NO_WINDOW,
        "kInpBadKind": I.BAD_KIND, "kInpCorrupt": I.CORRUPT}
    assert '"btdb_input"' in src and I.DEFAULT_NAME == "btdb_input"
    assert "kInpCrcLen = offsetof(InpCmd, result)" in src and I.C_RESULT == 56


# ---- the drain's safety rules, statically ------------------------------------------------------------------------
def test_drain_runs_on_the_main_run_loop_and_refuses_when_dormant():
    src = _src()
    op = _fn(src, "void input_open()", "void input_close()")
    assert "CFRunLoopTimerCreate(" in op and "&input_tick" in op
    assert "CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes)" in op
    assert "shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600)" in op and "shm_unlink(shm.c_str());" in op
    assert op.index("s->flags = kInpFlagActive;") < op.index("__atomic_store_n(reinterpret_cast<uint64_t*>(s->magic)")
    # (live-armed: the one relaxation, the bot's own matchmaking match, is compiled only into the matchmaking build;
    # tests/trace/test_live_armed.py pins it)
    ir = _fn(src, "bool input_refusing() {", "uint32_t input_deliver(")
    assert "#endif\n    return g_dormant || g_live_online;\n}" in ir
    tick = _fn(src, "void input_tick(", "void input_open()")
    assert "pthread_main_np() == 1" in tick and "kInpMaxPerTick" in tick and "heartbeat_wall_ns" in tick
    assert "g_inp.on_main ? input_deliver(c, now) : kInpNoWindow" in tick  # nothing off the main thread
    assert "crc != c.crc" in tick and "objc_autoreleasePoolPush()" in tick
    dl = _fn(src, "uint32_t input_deliver(", "uint32_t input_finish_pending()")
    # refusals before any Objective-C call: kind, dormant / live online, stale, then the target
    order = [dl.index(s) for s in ("return kInpBadKind;", "if (input_refusing()) return kInpDormant;",
                                   "return kInpStale;", "input_target(&t)")]
    assert order == sorted(order)
    assert "kInpStaleNs" in dl and "kInpMaxHoldMs" in dl
    fin = _fn(src, "uint32_t input_finish_pending()", "void input_tick(")
    assert fin.index("if (input_refusing()) return kInpDormant;") < fin.index("input_target(&t)")
    # go_dormant marks the segment; a live private match refuses too
    gd = _fn(src, "void go_dormant(", "void end_match(")
    assert gd.index("g_dormant = true;") < gd.index("input_mark(kInpFlagDormant, 0);")
    bm = _fn(src, "void begin_match(", "void hk_gs_process(")
    assert bm.index("if (live_online && !g_allow_online) {") < bm.index("g_live_online = live_online;") < \
        bm.index("if (!g_feat_trace) return;") < bm.index("trace_path(")
    assert "g_live_online = false;" in _fn(src, "void end_match(", "std::string trace_path(")
    # input never runs without the dormant rule: the CGameScreen::Process hook is armed for trace OR input, and a
    # failure there returns before input_open
    init = _fn(src, "void recorder_init()", "__attribute__((destructor))")
    # replay-dump: the replay hook too; btv-headless: and the harvest drain
    assert "if (g_feat_trace || g_feat_input || g_feat_replay || g_feat_harvest) {" in init
    assert init.index("g_gs_hook_installed = write_ptr(") < init.index("if (g_feat_replay) install_replay_hook();")
    assert init.index("g_gs_hook_installed = write_ptr(") < init.index("if (g_feat_input) input_open();")
    assert "input_close();" in _fn(src, "void recorder_fini()", "struct RecorderInit")
    # the handlers are the view's (never a system event): no event tap / HID API in the dylib
    for api in ("CGEventPost", "CGEventCreate", "CGWarpMouseCursorPosition", "NSApplication sendEvent",
                "postEvent:"):
        assert api not in src, api
    tgt = _fn(src, "bool input_target(", "inline NSPointX input_loc(")
    assert 'dlsym(RTLD_DEFAULT, "NSApp")' in tgt and '"AppDelegate"' in tgt and '"NSGLView"' in tgt
    assert '"m_pAppClass"' in tgt and "rp(capp, 0x18)" in tgt  # the handlers dereference both unchecked
    assert "objc_msgSend_stret" in tgt and '"contentRectForFrameRect:"' in tgt
    loc = _fn(src, "inline NSPointX input_loc(", "double input_uptime()")
    assert "t.frame.h - static_cast<double>(y)" in loc
    for sel in ("mouseDown:", "mouseUp:", "mouseMoved:", "mouseDragged:", "keyDown:", "keyUp:",
                "mouseEventWithType:location:modifierFlags:timestamp:windowNumber:context:eventNumber:clickCount:"
                "pressure:", "systemUptime"):
        assert f'"{sel}' in src or sel in src, sel


def test_features_default_is_todays_behaviour():
    src = _src()
    for f in ("g_feat_trace = true;", "g_feat_ring = true;", "g_feat_screen = true;", "g_feat_input = false;"):
        assert f in src, f
    pf = _fn(src, "std::string parse_features(", "void recorder_init()")
    assert 'getenv("BTDB_TRACE_FEATURES")' in pf and "if (e && *e) {" in pf
    init = _fn(src, "void recorder_init()", "__attribute__((destructor))")
    assert init.index('if (getenv("BTDB_TRACE_DISABLE")) return;') < init.index("parse_features(")
    for gate in ("if (g_feat_ring) ring_open();", "if (g_feat_screen && screen_open()) install_screen_hook();",
                 "if (g_feat_trace) {"):
        assert gate in init, gate


@pytest.mark.skipif(not BINARY.exists(), reason="binary copy game_data/bin/BTDB-Steam not present")
def test_the_names_the_drain_resolves_exist_in_the_binary():
    """Static evidence for the runtime lookups (class, accessor, ivars, handler selectors)."""
    data = BINARY.read_bytes()
    for name in (b"AppDelegate", b"NSGLView", b"glView", b"m_glView", b"m_pAppClass", b"mouseDown:", b"mouseUp:",
                 b"mouseMoved:", b"mouseDragged:", b"keyDown:", b"keyUp:", b"convertPoint:fromView:"):
        assert name + b"\0" in data, name


# ---- producer <-> drain mirror -----------------------------------------------------------------------------------
def test_round_trip_through_a_real_segment():
    name = f"btdb_inp_t{os.getpid() % 100000}"
    d = I.InputDrain.create(name, pid=4242)
    try:
        with I.InputSeg.attach(name) as seg:
            h = seg.header()
            assert seg.ready() and h.active and not h.dormant and h.pid == 4242 and h.n_slots == I.N_SLOTS
            assert (h.cmd_seq, h.done_seq, h.version, h.size) == (0, 0, 1, 4096)
            s1 = seg.issue(I.MOVE, 120.5, 64.0)
            s2 = seg.issue(I.KEY, keycode=KEYCODES["a"], hold_ms=0, chars="a")
            assert (s1, s2) == (1, 2) and seg.result(s1) is None
            c = seg.command(s1)
            assert (c.kind, c.x, c.y, c.result) == (I.MOVE, 120.5, 64.0, I.PENDING)
            assert d.tick() == 1  # the move; the key's down, then its up on the next tick
            assert seg.result(s1) == I.OK and seg.result(s2) is None
            assert d.tick() == 1 and seg.wait_done(s2, 0.5) == I.OK
            assert d.delivered == [("mouseMoved", 120.5, 64.0, 0, ""), ("keyDown", 0.0, 0.0, 0, "a"),
                                   ("keyUp", 0.0, 0.0, 0, "a")]
            h = seg.header()
            assert (h.cmd_seq, h.done_seq, h.last_error) == (2, 2, 0) and h.main_thread and h.age_s() < 5
    finally:
        d.close()
    assert not I.unlink(name)  # close() removed it


def test_stale_dormant_corrupt_and_bad_kind_are_refused():
    d = I.InputDrain()
    seg = I.InputSeg(d.buf)
    now = I.uptime_ns()
    s = seg.issue(I.CLICK, 10, 10, now_ns=now - 3_000_000_000)  # issued 3 s ago
    d.tick(now)
    with pytest.raises(I.InputRefused) as ei:
        seg.wait_done(s, 0.1)
    assert ei.value.result == I.STALE and not ei.value.dormant and seg.header().last_err_seq == s
    s = seg.issue(I.MOVE, 1, 1, now_ns=now + 1_000_000_000)  # from the future: another clock
    d.tick(now)
    assert seg.result(s) == I.STALE
    # a torn slot (crc mismatch) is not read; after TORN_TICKS ticks it is refused as corrupt
    s = seg.issue(I.MOVE, 5, 5, now_ns=now)
    off = I.OFF_CMDS + ((s - 1) % I.N_SLOTS) * I.CMD_SIZE
    struct.pack_into("<f", d.buf, off + I.C_X, 6.0)
    for _ in range(I.TORN_TICKS - 1):
        assert d.tick(now) == 0
    assert d.tick(now) == 1 and seg.result(s) == I.CORRUPT and d.delivered == []
    # an unknown kind (written raw, bypassing issue's check)
    raw = I.pack_command(s + 1, 99, issued_wall_ns=now)
    off = I.OFF_CMDS + (s % I.N_SLOTS) * I.CMD_SIZE
    d.buf[off:off + I.CMD_SIZE] = raw
    struct.pack_into("<Q", d.buf, I.OFF_CMD_SEQ, s + 1)
    d.tick(now)
    assert seg.result(s + 1) == I.BAD_KIND
    # dormant: everything refused, the flag says so
    d.go_dormant()
    s = seg.issue(I.CLICK, 10, 10, now_ns=now)
    d.tick(now)
    with pytest.raises(I.InputRefused) as ei:
        seg.wait_done(s, 0.1)
    assert ei.value.dormant and seg.header().dormant and d.delivered == []
    with pytest.raises(ValueError):
        seg.issue(42)
    with pytest.raises(ValueError):
        I.pack_command(1, I.KEY, chars="x" * 16)


def test_dormant_between_the_two_halves_never_releases():
    d = I.InputDrain()
    seg = I.InputSeg(d.buf)
    now = I.uptime_ns()
    s = seg.issue(I.CLICK, 50, 60, hold_ms=40, now_ns=now)
    assert d.tick(now) == 0  # down delivered, up pending (40 ms)
    assert d.tick(now + 10_000_000) == 0 and seg.result(s) is None
    d.go_dormant()
    assert d.tick(now + 20_000_000) == 1 and seg.result(s) == I.DORMANT
    assert [e[0] for e in d.delivered] == ["mouseMoved", "mouseDown"]


def test_rate_cap_and_ring_full():
    d = I.InputDrain()
    seg = I.InputSeg(d.buf)
    now = I.uptime_ns()
    seqs = [seg.issue(I.MOVE, k, k, now_ns=now) for k in range(I.N_SLOTS)]
    with pytest.raises(I.InputTimeout, match="ring full"):
        seg.issue(I.MOVE, 0, 0, now_ns=now)
    assert d.tick(now) == I.MAX_PER_TICK and seg.header().done_seq == I.MAX_PER_TICK
    assert d.tick(now) == I.MAX_PER_TICK and d.tick(now) == I.MAX_PER_TICK and d.tick(now) == 0
    assert all(seg.result(s) == I.OK for s in seqs)
    s = seg.issue(I.UP, 1, 1, now_ns=now)  # the ring wraps: slot 0 again
    assert s == I.N_SLOTS + 1 and d.tick(now) == 1 and seg.result(s) == I.OK
    with pytest.raises(I.InputTimeout, match="no answer"):
        seg.wait_done(seg.issue(I.MOVE, 1, 1), 0.02)  # nobody drains


def test_key_characters_follow_appkit():
    """``-[NSGLView keyDown:]`` reads only the event's characters (one unit; special-key map, else typed): an event
    without characters is ignored, so return / escape / backspace carry AppKit's control characters."""
    assert I.key_chars("a") == "a" and I.key_chars("A") == "a" and I.key_chars("7") == "7"
    assert I.key_chars("space") == " " and I.key_chars("minus") == "-" and I.key_chars("period") == "."
    assert (I.key_chars("return"), I.key_chars("escape"), I.key_chars("backspace")) == ("\r", "\x1b", "\x7f")
    assert all(I.key_chars(k) or k == "shift" for k in KEYCODES)


# ---- the backend -------------------------------------------------------------------------------------------------
def _backend(drain: I.InputDrain, **kw) -> I.InProcBackend:
    """An InProcBackend whose waits tick the drain (the dylib's 10 ms timer, deterministic)."""
    kw.setdefault("hold_ms", 0)
    return I.InProcBackend(seg=I.InputSeg(drain.buf), sleep=lambda s: drain.tick(), **kw)


def test_backend_protocol_window_points_and_drags():
    d = I.InputDrain(pid=777)
    b = _backend(d, pid=777)
    assert b.coords == "window"
    b.click(400.0, 300.0)
    b.move(10, 20)
    b.down(10, 20)
    b.move(10, 30)
    b.move(10, 40)
    b.up(10, 40)
    b.move(11, 41)
    b.key("return")
    b.click(5, 6, button="right")
    assert [k for _, k in b.issued] == [I.CLICK, I.MOVE, I.DOWN, I.DRAG_MOVE, I.DRAG_MOVE, I.UP, I.MOVE, I.KEY,
                                        I.CLICK]
    assert [e[:3] for e in d.delivered] == [
        ("mouseMoved", 400.0, 300.0), ("mouseDown", 400.0, 300.0), ("mouseUp", 400.0, 300.0),
        ("mouseMoved", 10.0, 20.0), ("mouseDown", 10.0, 20.0), ("mouseDragged", 10.0, 30.0),
        ("mouseDragged", 10.0, 40.0), ("mouseUp", 10.0, 40.0), ("mouseMoved", 11.0, 41.0),
        ("keyDown", 0.0, 0.0), ("keyUp", 0.0, 0.0), ("mouseMoved", 5.0, 6.0), ("rightMouseDown", 5.0, 6.0),
        ("rightMouseUp", 5.0, 6.0)]
    key = [e for e in d.delivered if e[0] == "keyDown"][0]
    assert key[3:] == (KEYCODES["return"], "\r")
    with pytest.raises(ValueError, match="no key code"):
        b.key("cmd")
    b.sleep(0)


def test_backend_refusals_are_input_errors():
    d = I.InputDrain(deliver=lambda c: I.NO_WINDOW)
    b = _backend(d)
    with pytest.raises(I.InputRefused) as ei:
        b.click(1, 1)
    assert ei.value.result == I.NO_WINDOW and ei.value.btv_input and not ei.value.dormant
    d2 = I.InputDrain()
    d2.go_dormant()
    with pytest.raises(I.InputNotReady) as ei:  # the flag is seen before anything is issued
        _backend(d2).click(1, 1)
    assert ei.value.dormant and ei.value.btv_input


def test_backend_readiness_pid_binding_and_missing_segment(tmp_path):
    d = I.InputDrain(pid=100)
    b = _backend(d, pid=100)
    ok, why = b.status()
    assert not ok and "no heartbeat" in why  # no tick yet
    d.tick()
    assert b.status() == (True, "")
    assert b.wait_ready(1.0) == (True, "")
    stale = I.uptime_ns() + 5_000_000_000
    assert "heartbeat" in b.status(now_ns=stale)[1]
    d.deactivate()
    assert "not active" in b.status()[1]
    # a relaunch: another pid's segment is never used
    b2 = I.InProcBackend(seg=I.InputSeg(d.buf), pid=101, sleep=lambda s: None)
    ok, why = b2.status()
    assert not ok and "pid 100" in why
    # a missing segment (the game runs without the input feature)
    attach_calls = []

    def missing(name):
        attach_calls.append(name)
        raise FileNotFoundError(name)

    clock = iter(range(0, 1000, 1))
    b3 = I.InProcBackend(name="btdb_input_nope", attach=missing, sleep=lambda s: None, clock=lambda: next(clock))
    ok, why = b3.wait_ready(3.0)
    assert not ok and "no input segment /btdb_input_nope" in why and attach_calls
    ok, why = b3.wait_ready(30.0, alive=lambda: False)
    assert not ok and why.startswith("the game exited")
    # dormant is final at once
    d4 = I.InputDrain()
    d4.tick()
    d4.go_dormant()
    ok, why = _backend(d4).wait_ready(30.0)
    assert not ok and "dormant" in why
    # aim drops the mapping of the old process (attach again on the next use)
    seen = []
    b5 = I.InProcBackend(attach=lambda n: seen.append(n) or I.InputSeg(d.buf), sleep=lambda s: None)
    b5.segment()
    assert b5.aim(100) and seen == ["btdb_input"]
