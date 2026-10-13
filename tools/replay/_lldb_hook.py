"""Read-only lldb hook for Battles TV replays (run by ``capture.py hook`` under Xcode's python with the lldb module).

Attaches to the running BTDB-Steam process, sets ONE breakpoint at the entry of
``Replays::CSpectateClient::DigestReplay(shared_ptr<array<CSpectateClient,2>>, shared_ptr<CReplay>)`` (file VA
0x1000ef82a) and, on every hit, only READS process memory:

    rsi -> std::shared_ptr<CReplay>  (passed by invisible reference)
    [rsi]            CReplay*
    CReplay+0x000    std::string matchID          (ParseReplayJSON @0x100317e3f)
    CReplay+0x030    SMatchMetadata; +0x00 std::string map (SMatchMetadata ctor @0x100179203)
    CReplay+0x190    players[0] name (SMatchMetadata+0x160, stride 0x68)
    CReplay+0x1f8    players[1] name
    CReplay+0x260    u64 createdAt                (ParseReplayJSON @0x100317f63)
    CReplay+0x290    std::vector<u8> begin, +0x298 end  -> the replay bytes (DownloadedReplay @0x10038878d)

then resumes the process at once. No registers or memory are written; the breakpoint is removed on detach.
Stand-alone on purpose: no bloonsim imports (it runs under a different Python).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time

import lldb  # provided by `lldb -P` on PYTHONPATH

DIGEST_REPLAY_VA = 0x1000EF82A
IMAGE_BASE = 0x100000000
#: first 16 bytes of DigestReplay in the analysed 6.24 binary (push rbp; mov rbp,rsp; push r15..rbx; sub rsp,0x88)
DIGEST_PROLOGUE = bytes.fromhex("554889e54157415641554154534881ec")
OFF_MATCH_ID, OFF_MAP, OFF_P0, OFF_P1, OFF_CREATED, OFF_DATA = 0x0, 0x30, 0x190, 0x1F8, 0x260, 0x290
MAX_REPLAY = 64 << 20


def log(msg: str) -> None:
    print(f"[hook {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def read(process: "lldb.SBProcess", addr: int, n: int) -> bytes:
    err = lldb.SBError()
    b = process.ReadMemory(addr, n, err)
    if not err.Success() or b is None:
        raise RuntimeError(f"read {n} bytes at {addr:#x}: {err.GetCString()}")
    return bytes(b)


def u64(process: "lldb.SBProcess", addr: int) -> int:
    return struct.unpack("<Q", read(process, addr, 8))[0]


def std_string(process: "lldb.SBProcess", addr: int) -> str | None:
    """libc++ (alternate layout off, x86_64) std::string: byte0 & 1 -> long {cap, size, ptr}; else short."""
    try:
        raw = read(process, addr, 24)
        if raw[0] & 1:
            size, ptr = struct.unpack_from("<QQ", raw, 8)
            if size > 4096:
                return None
            return read(process, ptr, size).decode("utf-8", "replace")
        size = raw[0] >> 1
        return raw[1:1 + size].decode("utf-8", "replace")
    except Exception:
        return None


def module_slide(target: "lldb.SBTarget") -> int:
    mod = target.GetModuleAtIndex(0)
    for i in range(target.GetNumModules()):
        m = target.GetModuleAtIndex(i)
        if m.GetFileSpec().GetFilename() == "BTDB-Steam":
            mod = m
            break
    hdr = mod.GetObjectFileHeaderAddress()
    return hdr.GetLoadAddress(target) - IMAGE_BASE


def dump_replay(process: "lldb.SBProcess", thread: "lldb.SBThread", out_dir: str) -> str | None:
    frame = thread.GetFrameAtIndex(0)
    rsi = frame.FindRegister("rsi").GetValueAsUnsigned()
    replay = u64(process, rsi)
    begin, end = u64(process, replay + OFF_DATA), u64(process, replay + OFF_DATA + 8)
    size = end - begin
    if not (0 < size <= MAX_REPLAY):
        log(f"skip: implausible replay size {size}")
        return None
    data = read(process, begin, size)
    sha = hashlib.sha256(data).hexdigest()
    match_id = std_string(process, replay + OFF_MATCH_ID)
    meta = {
        "format": "btdb-replay-dump", "version": 1, "source": "lldb:DigestReplay",
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "game_version": "6.24",
        "match_id": match_id or None, "map": std_string(process, replay + OFF_MAP) or None,
        "players": [{"name": std_string(process, replay + OFF_P0)}, {"name": std_string(process, replay + OFF_P1)}],
        "created_at_ms": u64(process, replay + OFF_CREATED), "sha256": sha, "size": size,
    }
    safe = "".join(c for c in (match_id or "") if c.isalnum() or c in "-_") or sha[:16]
    path = os.path.join(out_dir, f"{safe}.btdbreplay")
    if os.path.exists(path):
        with open(path, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() == sha:
                log(f"already have {os.path.basename(path)}")
                return path
        path = os.path.join(out_dir, f"{safe}_{sha[:8]}.btdbreplay")
    with open(path + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(path + ".tmp", path)
    with open(path + ".meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    log(f"saved {os.path.basename(path)} ({size} bytes, map={meta['map']}, match={match_id})")
    return path


def wait_state(listener: "lldb.SBListener", want: set[int], timeout: float) -> int | None:
    deadline = time.time() + timeout
    ev = lldb.SBEvent()
    while time.time() < deadline:
        if listener.WaitForEvent(1, ev) and lldb.SBProcess.EventIsProcessEvent(ev):
            st = lldb.SBProcess.GetStateFromEvent(ev)
            if st in want:
                return st
    return None


def run(pid: int, out_dir: str, duration: float | None) -> int:
    os.makedirs(out_dir, exist_ok=True)
    dbg = lldb.SBDebugger.Create()
    dbg.SetAsync(True)
    target = dbg.CreateTarget("")
    listener = dbg.GetListener()
    err = lldb.SBError()
    process = target.AttachToProcessWithID(listener, pid, err)
    if not err.Success():
        log(f"attach failed: {err.GetCString()}")
        return 2
    if wait_state(listener, {lldb.eStateStopped}, 30) is None:
        log("attach: process did not stop")
        process.Detach()
        return 2
    rc = 0
    bp = None
    try:
        slide = module_slide(target)
        addr = DIGEST_REPLAY_VA + slide
        prologue = read(process, addr, len(DIGEST_PROLOGUE))
        if prologue != DIGEST_PROLOGUE:
            log(f"version mismatch: bytes at DigestReplay {prologue.hex()} != {DIGEST_PROLOGUE.hex()}; not hooking")
            return 3
        bp = target.BreakpointCreateByAddress(addr)
        log(f"attached to {pid}; breakpoint at {addr:#x} (slide {slide:#x}); open Battles TV and watch replays."
            " Ctrl-C to detach.")
        process.Continue()
        t_end = None if duration is None else time.time() + duration
        ev = lldb.SBEvent()
        while t_end is None or time.time() < t_end:
            if not listener.WaitForEvent(1, ev) or not lldb.SBProcess.EventIsProcessEvent(ev):
                continue
            st = lldb.SBProcess.GetStateFromEvent(ev)
            if st in (lldb.eStateExited, lldb.eStateDetached, lldb.eStateCrashed):
                log("process ended")
                return 0
            if st != lldb.eStateStopped or lldb.SBProcess.GetRestartedFromEvent(ev):
                continue
            for thread in process:
                if thread.GetStopReason() == lldb.eStopReasonBreakpoint:
                    try:
                        dump_replay(process, thread, out_dir)
                    except Exception as e:  # never leave the game stopped
                        log(f"dump failed: {e}")
            process.Continue()
    except KeyboardInterrupt:
        log("Ctrl-C: detaching")
    finally:
        try:
            if bp is not None and bp.IsValid():
                target.BreakpointDelete(bp.GetID())
            process.Detach()
        except Exception as e:
            log(f"detach: {e}")
            rc = 1
        lldb.SBDebugger.Destroy(dbg)
    return rc


def selftest(binary: str) -> int:
    """Static: load the binary as a target (no process) and check the symbol and prologue bytes."""
    dbg = lldb.SBDebugger.Create()
    target = dbg.CreateTarget(binary)
    if not target.IsValid():
        print("selftest: cannot load", binary)
        return 2
    found = []
    for name in ("Replays::CSpectateClient::DigestReplay",):
        scl = target.FindFunctions(name)
        for i in range(scl.GetSize()):
            sym = scl.GetContextAtIndex(i).GetSymbol()
            found.append(sym.GetStartAddress().GetFileAddress())
    ok_sym = DIGEST_REPLAY_VA in found
    err = lldb.SBError()
    addr = target.ResolveFileAddress(DIGEST_REPLAY_VA)
    data = target.ReadMemory(addr, len(DIGEST_PROLOGUE), err)
    ok_bytes = err.Success() and bytes(data) == DIGEST_PROLOGUE
    print(json.dumps({"symbol_addresses": [hex(a) for a in found], "symbol_ok": ok_sym,
                      "prologue_ok": ok_bytes, "lldb": lldb.SBDebugger.GetVersionString().splitlines()[0]}))
    lldb.SBDebugger.Destroy(dbg)
    return 0 if ok_sym and ok_bytes else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int)
    ap.add_argument("--out")
    ap.add_argument("--duration", type=float)
    ap.add_argument("--selftest")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest(a.selftest)
    return run(a.pid, a.out, a.duration)


if __name__ == "__main__":
    sys.exit(main())
