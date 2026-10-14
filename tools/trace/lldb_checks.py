"""Dynamic engine checks on the real game with the lldb Python API (read-only breakpoints, no memory writes).

Run from a normal Python (it re-launches itself inside Xcode's lldb)::

    python3 tools/trace/lldb_checks.py --wait [--checks swap29,grid,...] [--timeout 900]
    python3 tools/trace/lldb_checks.py --pid 12345 ...
    python3 tools/trace/lldb_checks.py --list

``--wait`` waits for the next BTDB-Steam process to start (launch it with tools/trace/launch_traced.py or Steam);
``--pid`` attaches to a running one. The script detaches at the end; the game keeps running.
Each check prints ``RESULT <check>: <resolved value>`` lines. Offsets/addresses come from btdb_layout.json
(statically verified by gen_layout.py); the image slide is applied at runtime.

Checks (see docs/ground_truth/RUNBOOK.md for what to do in game):
  swap29         engine_semantics #29 upgrade swap replay: tower/weapon state before and after every upgrade,
                 plus AoE ranges and initial projectile pierce of upgraded towers; known cases resolve
                 ``UnknownsConfig.upgrade_swap_replay`` (none / replay / rebuild / rebuild_file_order)
  grid           CBloonManager grid cell size (+0x30b8/+0x30bc) and the CGlobalVariables size it comes from
  bloonstore     BloonStoreCap (CBloonStore+0x1f8) of live Bloonchippers
  child_spacing  PopBloon child spacing (xmm2 at 0x10010b330) per parent type
  ray_radii      RayIntersect collision radius per bloon type (xmm3 at the Intersects call)
  boost_tick     number of power-tracker updates before each power first becomes ready (sim: ES §9.1)
"""

from __future__ import annotations

import json
import os
import shlex
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAYOUT_JSON = os.path.join(HERE, "btdb_layout.json")
PROCESS_NAME = "BTDB-Steam"
ALL_CHECKS = ("swap29", "grid", "bloonstore", "child_spacing", "ray_radii", "boost_tick")

BLOON_TYPES = {0x1: "TestBloon", 0x2: "Red", 0x4: "Blue", 0x8: "Green", 0x10: "Yellow", 0x20: "Pink",
               0x40: "Black", 0x80: "White", 0x100: "Lead", 0x200: "Zebra", 0x400: "Rainbow", 0x800: "Ceramic",
               0x1000: "MOAB", 0x2000: "BFB", 0x4000: "ZOMG"}

# swap29 known cases (docs/simulator/upgrade_diff_report.md §0): (tower, purchase order) -> what to measure and
# the value each upgrade_swap_replay policy predicts.
KNOWN_CASES = {
    ("TackTower", "1111"): ("cooldown", "Ring of Fire weapon CooldownTime (+0x194)",
                            {"none": 1.324286, "replay": 0.202286, "rebuild": 0.202286, "rebuild_file_order": 0.202286}),
    ("DartMonkey", "222"): ("pierce", "Triple Darts initial pierce (max over projectiles)",
                            {"none": 1, "replay": 5, "rebuild": 5, "rebuild_file_order": 5}),
    ("BananaFarm", "11222"): ("max_shots", "bank MaxShots (+0x130)",
                              {"none": 45, "replay": 63, "rebuild": 63, "rebuild_file_order": 63}),
    ("BananaFarm", "22211"): ("max_shots", "bank MaxShots (+0x130) (control: all policies 63)",
                              {"none": 63, "replay": 63, "rebuild": 63, "rebuild_file_order": 63}),
    ("TackTower", "11112"): ("aoe_range", "Ring of Fire AoE range (GetBloonsInRange from CAreaOfEffectTask)",
                             {"none": 80, "replay": 80, "rebuild": 90, "rebuild_file_order": 90}),
    ("MonkeySub", "221"): ("pierce", "Barbed + Airburst dart initial pierce (max over projectiles)",
                           {"none": 3, "replay": 3, "rebuild": 3, "rebuild_file_order": 1}),
    ("Bloonchipper", "11"): ("store_cap", "BloonStoreCap (+0x1f8) after the p1t2 swap (Suckier itself is not "
                                          "readable with the verified offsets)", {}),
}


# ======================================================================================================== outer
def outer_main(argv: list[str]) -> int:
    if "--list" in argv:
        print(__doc__)
        return 0
    if not os.path.exists(LAYOUT_JSON):
        print("btdb_layout.json missing: run tools/trace/gen_layout.py first")
        return 2
    me = os.path.abspath(__file__)
    cmd = ["xcrun", "lldb", "--batch", "-o", "command script import " + shlex.quote(me),
           "-o", "btdb_checks " + " ".join(shlex.quote(a) for a in argv)]
    print("$", " ".join(shlex.quote(c) for c in cmd), flush=True)
    return subprocess.run(cmd).returncode


# ======================================================================================================== lldb side
def __lldb_init_module(debugger, internal_dict):  # noqa: N807 (lldb hook name)
    debugger.HandleCommand("command script add -f %s.btdb_checks_command btdb_checks" % __name__)


def btdb_checks_command(debugger, command, exe_ctx, result, internal_dict):
    import argparse

    ap = argparse.ArgumentParser(prog="btdb_checks")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pid", type=int)
    g.add_argument("--wait", action="store_true", help="wait for the next BTDB-Steam process")
    ap.add_argument("--checks", default=",".join(ALL_CHECKS))
    ap.add_argument("--timeout", type=float, default=900.0, help="wall seconds before giving up")
    ap.add_argument("--samples", type=int, default=5, help="samples per bloon type (child_spacing, ray_radii)")
    try:
        a = ap.parse_args(shlex.split(command))
    except SystemExit:
        return
    names = [c.strip() for c in a.checks.split(",") if c.strip()]
    bad = [c for c in names if c not in ALL_CHECKS]
    if bad:
        print("unknown checks: %s (known: %s)" % (", ".join(bad), ", ".join(ALL_CHECKS)))
        return
    Session(debugger, a, names).run()


class Mem:
    def __init__(self, process, slide):
        import lldb

        self.lldb = lldb
        self.p = process
        self.slide = slide

    def read(self, addr, n):
        err = self.lldb.SBError()
        b = self.p.ReadMemory(addr, n, err)
        if not err.Success() or b is None:
            raise MemoryError("read %#x+%d: %s" % (addr, n, err.GetCString()))
        return b

    def u8(self, a):
        return self.read(a, 1)[0]

    def u32(self, a):
        return struct.unpack("<I", self.read(a, 4))[0]

    def i32(self, a):
        return struct.unpack("<i", self.read(a, 4))[0]

    def u64(self, a):
        return struct.unpack("<Q", self.read(a, 8))[0]

    def f32(self, a):
        return struct.unpack("<f", self.read(a, 4))[0]

    def ptr(self, a):
        return self.u64(a)

    # CCryptVar: value = enc ^ s_Key[key & 15]
    def _key32(self, table, k):
        return self.u32(table + self.slide + 4 * (k & 15))

    def crypt_u32(self, a, table):
        return self.u32(a) ^ self._key32(table, self.u8(a + 4))

    def crypt_i32(self, a, table):
        return struct.unpack("<i", struct.pack("<I", self.crypt_u32(a, table)))[0]

    def crypt_f32(self, a, table):
        return struct.unpack("<f", struct.pack("<I", self.crypt_u32(a, table)))[0]

    def crypt_i64(self, a, table):
        k = self.u8(a + 8)
        v = self.u64(a) ^ self.u64(table + self.slide + 8 * (k & 15))
        return struct.unpack("<q", struct.pack("<Q", v))[0]

    def vec_ptrs(self, a, limit=4096):
        b, e = self.u64(a), self.u64(a + 8)
        if not b or e < b:
            return []
        n = min((e - b) // 8, limit)
        raw = self.read(b, 8 * n) if n else b""
        return list(struct.unpack("<%dQ" % n, raw))

    def std_string(self, a):
        b0 = self.u8(a)
        if b0 & 1:
            n, data = self.u64(a + 8), self.u64(a + 0x10)
            return self.read(data, min(n, 4096)).decode("utf-8", "replace") if n else ""
        n = b0 >> 1
        return self.read(a + 1, n).decode("utf-8", "replace") if n else ""

    def tree(self, map_addr, guard=512):
        """libc++ std::map nodes in order (map_addr = address of the map object: begin_node, end_node.left, size)."""
        node, end = self.u64(map_addr), map_addr + 8
        out = []
        while node and node != end and len(out) < guard:
            out.append(node)
            r = self.u64(node + 8)
            if r:
                node = r
                while self.u64(node):
                    node = self.u64(node)
            else:
                while True:
                    parent = self.u64(node + 0x10)
                    if self.u64(parent) == node:
                        node = parent
                        break
                    node = parent
        return out


class Ctx:
    """Registers of the stopped frame."""

    def __init__(self, frame):
        self.frame = frame

    def reg(self, name):
        return self.frame.FindRegister(name).GetValueAsUnsigned()

    def xmm_f32(self, name, lane=0):
        import lldb

        v = self.frame.FindRegister(name)
        data = v.GetData()
        err = lldb.SBError()
        f = data.GetFloat(err, 4 * lane)
        return f if err.Success() else float("nan")


class Session:
    def __init__(self, debugger, args, names):
        import lldb

        self.lldb = lldb
        self.dbg = debugger
        self.args = args
        with open(LAYOUT_JSON, encoding="utf-8") as f:
            self.L = json.load(f)
        self.lay = self.L["layout"]
        self.ev = {e["name"]: int(e["address"], 16) for e in self.L["evidence"]}
        self.fn = self.L["functions"]
        self.data = self.L["data"]
        self.check_names = names
        self.tower_names = []
        self.tower_mode = 0
        self.process = None
        self.target = None
        self.mem = None
        self.handlers = {}
        self.bps = []
        self.checks = []

    # ---- helpers used by checks ----
    def F(self, sym_prefix):
        for k, v in self.fn.items():
            if k.startswith(sym_prefix):
                return v
        raise KeyError(sym_prefix)

    def key(self, kind):
        return self.data["CCryptStoreXORStaticRandKey<%s>::s_Key" % kind]

    def bloon_type(self, bloon):
        info = self.mem.ptr(bloon + self.lay["BLOON"]["INFO"])
        t = self.mem.u32(info + self.lay["BINFO"]["TYPE"]) if info else 0
        return BLOON_TYPES.get(t, "?%#x" % t)

    def load_tower_names(self, gsp):
        if self.tower_names or not gsp:
            return
        try:
            tf = self.mem.ptr(gsp + self.lay["GSP"]["TF"])
            conv = tf + self.lay["TF"]["CONVERTOR"]
            for node in self.mem.tree(conv + self.lay["CONV"]["CATEGORIES"]):
                if self.mem.u32(node + self.lay["CONV"]["NODE_KEY"]) != 0:
                    continue
                cat = node + self.lay["CONV"]["NODE_VALUE"]
                self.tower_mode = self.mem.u32(cat + self.lay["CONV"]["CAT_MODE"])
                names = cat + self.lay["CONV"]["CAT_NAMES"]
                b, e = self.mem.u64(names), self.mem.u64(names + 8)
                self.tower_names = [self.mem.std_string(b + 24 * i) for i in range((e - b) // 24)]
                break
        except MemoryError as exc:
            print("  (tower names unavailable: %s)" % exc)

    def tower_name(self, tower):
        flag = self.mem.u64(tower + self.lay["TOWER"]["TYPE"])
        if self.tower_mode:
            i = flag
        else:
            i = flag.bit_length() - 1 if flag and flag & (flag - 1) == 0 else -1
        return self.tower_names[i] if 0 <= i < len(self.tower_names) else "?%#x" % flag

    def tower_of_weapon(self, w):
        return self.mem.ptr(w + self.lay["WEAPON"]["TOWER"]) if w else 0

    def tower_of_task(self, k):
        return self.tower_of_weapon(self.mem.ptr(k + self.lay["TASK"]["WEAPON"]))

    def class_name(self, obj):
        try:
            vt = self.mem.ptr(obj)
            ti = self.mem.ptr(vt - 8)
            np = self.mem.ptr(ti + 8) & ~(1 << 63)
            raw = self.mem.read(np, 128)
            return raw.split(b"\0", 1)[0].decode("ascii", "replace")
        except MemoryError:
            return "?"

    def bp(self, unslid, handler):
        addr = unslid + self.slide
        b = self.target.BreakpointCreateByAddress(addr)
        if not b.IsValid() or b.GetNumLocations() == 0:
            raise RuntimeError("cannot set a breakpoint at %#x" % unslid)
        self.handlers.setdefault(unslid, []).append(handler)
        self.bps.append(b)
        return b

    # ---- attach / run ----
    def attach(self):
        lldb = self.lldb
        self.dbg.SetAsync(True)
        err = lldb.SBError()
        self.target = self.dbg.CreateTarget("")
        listener = self.dbg.GetListener()
        if self.args.pid:
            print("attaching to pid %d ..." % self.args.pid)
            self.process = self.target.AttachToProcessWithID(listener, self.args.pid, err)
        else:
            print("waiting for the next %s process (start the game now) ..." % PROCESS_NAME)
            self.process = self.target.AttachToProcessWithName(listener, PROCESS_NAME, True, err)
        if not err.Success() or not self.process or not self.process.IsValid():
            raise RuntimeError("attach failed: %s (see RUNBOOK: Developer Tools access / SIP)" % err.GetCString())
        self.wait_stopped(30)
        mod = None
        for m in self.target.module_iter():
            if m.GetFileSpec().GetFilename() == PROCESS_NAME:
                mod = m
        if mod is None:
            raise RuntimeError("BTDB-Steam module not found in the target")
        uuid = mod.GetUUIDString().upper()
        if uuid != self.L["binary_uuid"].upper():
            raise RuntimeError("UUID %s != verified build %s: offsets do not apply" % (uuid, self.L["binary_uuid"]))
        load = mod.GetObjectFileHeaderAddress().GetLoadAddress(self.target)
        self.slide = load - self.L["image_base"]
        self.mem = Mem(self.process, self.slide)
        print("attached: pid %d, slide %#x, UUID ok" % (self.process.GetProcessID(), self.slide))

    def wait_stopped(self, timeout):
        lldb = self.lldb
        listener = self.dbg.GetListener()
        end = time.time() + timeout
        while time.time() < end:
            if self.process.GetState() == lldb.eStateStopped:
                return True
            ev = lldb.SBEvent()
            listener.WaitForEvent(1, ev)
        return self.process.GetState() == lldb.eStateStopped

    def run(self):
        lldb = self.lldb
        try:
            self.attach()
            for n in self.check_names:
                c = CHECK_CLASSES[n](self)
                c.arm()
                self.checks.append(c)
                print("[%s] armed: %s" % (n, c.instructions))
            listener = self.dbg.GetListener()
            deadline = time.time() + self.args.timeout
            self.process.Continue()
            while time.time() < deadline and not all(c.done for c in self.checks):
                ev = lldb.SBEvent()
                if not listener.WaitForEvent(1, ev):
                    continue
                if not lldb.SBProcess.EventIsProcessEvent(ev):
                    continue
                st = lldb.SBProcess.GetStateFromEvent(ev)
                if st in (lldb.eStateExited, lldb.eStateDetached, lldb.eStateCrashed):
                    print("process ended (state %d)" % st)
                    break
                if st != lldb.eStateStopped or lldb.SBProcess.GetRestartedFromEvent(ev):
                    continue
                for th in self.process:
                    if th.GetStopReason() != lldb.eStopReasonBreakpoint:
                        continue
                    fr = th.GetFrameAtIndex(0)
                    pc = fr.GetPC() - self.slide
                    for h in self.handlers.get(pc, ()):
                        try:
                            h(Ctx(fr))
                        except MemoryError as exc:
                            print("  read failed at %#x: %s" % (pc, exc))
                for c in self.checks:
                    if c.done and not c.disarmed:
                        c.disarm()
                self.process.Continue()
            if time.time() >= deadline:
                print("timeout after %.0f s" % self.args.timeout)
        finally:
            self.finish()

    def finish(self):
        lldb = self.lldb
        print("")
        for c in self.checks:
            for line in c.results():
                print("RESULT %s: %s" % (c.name, line))
        if self.process is not None and self.process.IsValid() and \
                self.process.GetState() not in (lldb.eStateExited, lldb.eStateDetached):
            for b in self.bps:
                self.target.BreakpointDelete(b.GetID())
            if self.process.GetState() == lldb.eStateRunning:
                self.process.Stop()
                self.wait_stopped(10)
            self.process.Detach()
            print("detached; the game keeps running")


# ======================================================================================================== checks
class Check:
    name = ""
    instructions = ""

    def __init__(self, s):
        self.s = s
        self.done = False
        self.disarmed = False
        self.my_bps = []

    def bp(self, unslid, handler, enabled=True):
        b = self.s.bp(unslid, handler)
        b.SetEnabled(enabled)
        self.my_bps.append(b)
        return b

    def disarm(self):
        for b in self.my_bps:
            b.SetEnabled(False)
        self.disarmed = True

    def results(self):
        return []


class GridCheck(Check):
    name = "grid"
    instructions = "starts as soon as a match runs (RebuildGrid every tick)"

    def arm(self):
        self.value = None
        self.bp(self.s.ev["chk.grid_read"], self.hit)

    def hit(self, c):
        m, L = self.s.mem, self.s.lay
        bm = c.reg("r14")
        gv = m.ptr(self.s.data["CGlobalVariables::pInstance"] + self.s.slide)
        w, h = (m.i32(gv), m.i32(gv + 4)) if gv else (0, 0)
        self.value = (m.f32(bm + L["BM"]["CELL_W"]), m.f32(bm + L["BM"]["CELL_H"]), w, h)
        self.done = True

    def results(self):
        if self.value is None:
            return ["not observed (no match was running)"]
        cw, ch, w, h = self.value
        return ["cell = %.1f x %.1f px (CBloonManager+0x30b8/+0x30bc) from CGlobalVariables %d x %d "
                "(int(w/24), int(h/16)); sim GRID_CELL_PX = (20.0, 20.0) -> %s"
                % (cw, ch, w, h, "MATCH" if (cw, ch) == (20.0, 20.0) else "DIFFERENT")]


class BloonStoreCheck(Check):
    name = "bloonstore"
    instructions = "place a Bloonchipper (and upgrade it) while bloons are on screen"

    def arm(self):
        self.seen = {}
        self.bp(self.s.ev["chk.bloonstore_cap"], self.hit)

    def hit(self, c):
        m = self.s.mem
        w = c.reg("rbx")
        cap = m.u32(w + self.s.lay["WEAPON"]["STORE_CAP"])
        t = self.s.tower_of_weapon(w)
        key = (t, cap)
        if key not in self.seen:
            ul = (m.crypt_u32(t + self.s.lay["TOWER"]["UL0"], self.s.key("unsigned int")),
                  m.crypt_u32(t + self.s.lay["TOWER"]["UL1"], self.s.key("unsigned int"))) if t else (0, 0)
            self.seen[key] = (self.s.tower_name(t) if t else "?", ul, c.reg("r15"))
            print("  [bloonstore] %s %d/%d: cap %d (stored load %d)" % (self.seen[key][0], ul[0], ul[1], cap,
                                                                        self.seen[key][2]))
        if len(self.seen) >= 3:
            self.done = True

    def results(self):
        if not self.seen:
            return ["not observed (static: CBloonStore ctor default 10 @0x100355791; sim bloon_store_default_cap=6)"]
        return ["%s %d/%d: BloonStoreCap = %d (static default 10; sim knob bloon_store_default_cap = 6)"
                % (n, ul[0], ul[1], cap) for (t, cap), (n, ul, _) in self.seen.items()]


class ChildSpacingCheck(Check):
    name = "child_spacing"
    instructions = "pop bloons that have children (any round with Black/White/Zebra/Rainbow/Ceramic/MOAB-class)"

    def arm(self):
        self.samples = {}
        self.bp(self.s.ev["chk.popbloon_spacing"], self.hit)

    def hit(self, c):
        parent = c.reg("r14")
        t = self.s.bloon_type(parent)
        lst = self.samples.setdefault(t, [])
        if len(lst) < self.s.args.samples:
            lst.append(c.xmm_f32("xmm2"))
        if len(self.samples) >= 6 and all(len(v) >= self.s.args.samples for v in self.samples.values()):
            self.done = True

    def results(self):
        if not self.samples:
            return ["not observed"]
        return ["parent %s: spacing %s px (rule: min((maxX - minX) * 0.5, 20))"
                % (t, sorted(set(round(x, 4) for x in v))) for t, v in sorted(self.samples.items())]


class RayRadiiCheck(Check):
    name = "ray_radii"
    instructions = "a RayIntersect weapon must fire (e.g. Sniper/Super Monkey laser paths; see RUNBOOK)"

    def arm(self):
        self.samples = {}
        self.bp(self.s.ev["chk.ray_call"], self.hit)

    def hit(self, c):
        t = self.s.bloon_type(c.reg("r15"))
        lst = self.samples.setdefault(t, [])
        if len(lst) < self.s.args.samples:
            lst.append(c.xmm_f32("xmm3"))

    def results(self):
        if not self.samples:
            return ["not observed (static: radius = sprite height + (-20 MOAB-class | -3 others))"]
        return ["%s: radius %s px" % (t, sorted(set(round(x, 4) for x in v))) for t, v in sorted(self.samples.items())]


class BoostTickCheck(Check):
    name = "boost_tick"
    instructions = "attach BEFORE the match starts (menu); then start a match with powers and wait until " \
                   "every power is ready (about 30-60 s of game time)"

    def arm(self):
        self.started = False
        self.calls = {}  # profile -> number of CGameProfile::Process calls since StartGame
        self.last = {}  # (profile, key) -> elapsed at the previous call
        self.ready = {}  # (profile, key) -> (updates before ready, elapsed)
        self.bp(self.s.F("CGameScreen::StartGame"), self.start)
        self.bp(self.s.F("CGameProfile::Process"), self.hit)

    def start(self, c):
        self.started = True
        self.calls.clear()
        self.last.clear()
        self.ready.clear()
        print("  [boost_tick] StartGame: counting tracker updates")

    def hit(self, c):
        if not self.started:
            return
        m, L = self.s.mem, self.s.lay
        prof = c.reg("rdi")
        n = self.calls.get(prof, 0) + 1
        self.calls[prof] = n
        for node in m.tree(prof + L["PROFILE"]["TRACKERS"], guard=32):
            k = m.u64(node + L["TRACKER"]["NODE_KEY"])
            tr = node + L["TRACKER"]["NODE_VALUE"]
            e = m.crypt_f32(tr + L["TRACKER"]["ELAPSED"], self.s.key("float"))
            key = (prof, k)
            prev = self.last.get(key)
            self.last[key] = e
            # Update: "if elapsed < duration: elapsed += dt" -> the first call whose elapsed equals the previous
            # call's elapsed shows that the previous value had reached the duration (ready)
            if key not in self.ready and prev is not None and e == prev and n > 2:
                # value at entry of call n-1 was already ready -> it had (n - 2) updates
                self.ready[key] = (n - 2, prev)
                print("  [boost_tick] profile %#x power %#x ready after %d updates (elapsed %.6f)"
                      % (prof, k, n - 2, prev))
        if self.last and len(self.ready) >= len(self.last):
            self.done = True

    def results(self):
        if not self.started:
            return ["not observed (attach before the match starts)"]
        if not self.ready:
            return ["no power became ready within the session"]
        return ["power key %#x: ready after %d tracker updates (elapsed %.6f); the sim's first accepted "
                "ActivatePower stamp should equal this count (ES §9.1; sim expects 901, engine_semantics "
                "900 vs 901)" % (k, n, e) for (p, k), (n, e) in sorted(self.ready.items())]


class Swap29Check(Check):
    name = "swap29"
    instructions = ("buy upgrades in these orders (path 1 = '1'): Tack 1111, Tack 11112, Dart 222, Banana Farm "
                    "11222 and 22211, Sub 221, Bloonchipper 11; let each tower fight for ~30 s after the last one")

    def arm(self):
        self.pending = {}  # tower -> (path, before snapshot)
        self.orders = {}  # tower -> purchase order string observed
        self.log = []  # (name, order, before, after)
        self.watch = {}  # tower -> (name, order, metric): towers whose AoE range / pierce is being sampled
        self.metric = {}  # (name, order) -> list of values
        self.cur_aoe = None
        self.seen_proj = set()
        # GetBloonsInRange / OnCollision fire constantly: those breakpoints are enabled only while a watch needs them
        self.bp(self.s.F("CTowerManager::UpgradeTower"), self.enter)
        self.bp(self.s.ev["chk.upgrade_exit"], self.exit)
        self.bp_aoe = [self.bp(self.s.F("CAreaOfEffectTask::FireAt"), self.aoe_enter, False),
                       self.bp(self.s.F("CBloonManager::GetBloonsInRange"), self.in_range, False)]
        self.bp_pierce = [self.bp(self.s.F("CProjectile::OnCollision"), self.collision, False)]

    SAMPLES = 20

    def _update_lazy(self):
        need = {m for (_, _, m) in self.watch.values()}
        for b in self.bp_aoe:
            b.SetEnabled("aoe_range" in need)
        for b in self.bp_pierce:
            b.SetEnabled("pierce" in need)

    def _sample(self, tower, value):
        name, order, metric = self.watch[tower]
        vals = self.metric[(name, order)]
        vals.append(value)
        if len(vals) >= self.SAMPLES:
            del self.watch[tower]
            self._update_lazy()
            print("    [swap29] %s %s: %d %s samples collected" % (name, order, len(vals), metric))

    def snapshot(self, t):
        m, L = self.s.mem, self.s.lay
        ku, ki = self.s.key("unsigned int"), self.s.key("int")
        snap = {"ul": (m.crypt_u32(t + L["TOWER"]["UL0"], ku), m.crypt_u32(t + L["TOWER"]["UL1"], ku)),
                "weapons": []}
        W = L["WEAPON"]
        for i, slot in enumerate(m.vec_ptrs(t + L["TOWER"]["SLOTS"], 64)):
            w = m.ptr(slot + L["SLOT"]["WEAPON"]) if slot else 0
            if not w:
                snap["weapons"].append((i, 0, "-", None))
                continue
            snap["weapons"].append((i, w, self.s.class_name(w), {
                "fire_delay": m.f32(w + W["FIRE_DELAY"]), "cooldown": m.f32(w + W["COOLDOWN"]),
                "range": m.f32(w + W["RANGE"]), "max_shots": m.crypt_u32(w + W["MAX_SHOTS"], ku),
                "ammo_cap": m.crypt_i32(w + W["AMMO_CAP"], ki), "store_cap": m.u32(w + W["STORE_CAP"]),
                "manual": m.u8(w + W["MANUAL"])}))
        return snap

    def enter(self, c):
        tm, tower, path = c.reg("rdi"), c.reg("rsi"), c.reg("rdx") & 0xFFFFFFFF
        self.s.load_tower_names(self.s.mem.ptr(tm + self.s.lay["TM"]["GSP"]))
        self.pending[tower] = (path, self.snapshot(tower))

    def exit(self, c):
        tower = c.reg("r14")
        ok = c.reg("r13") & 0xFF
        if tower not in self.pending:
            return
        path, before = self.pending.pop(tower)
        if not ok:
            return
        after = self.snapshot(tower)
        name = self.s.tower_name(tower)
        order = self.orders.get(tower, "?" * (before["ul"][0] + before["ul"][1]) if sum(before["ul"]) else "")
        order += str(path + 1)
        self.orders[tower] = order
        self.log.append((name, order, before, after))
        print("  [swap29] %s upgrade path %d -> %d/%d (order %s)" % (name, path + 1, after["ul"][0], after["ul"][1],
                                                                      order))
        for (i, w0, c0, f0), (j, w1, c1, f1) in zip(before["weapons"], after["weapons"]):
            swapped = "SWAPPED" if w0 != w1 else "same object"
            print("    slot %d: %s -> %s (%s)" % (i, c0, c1, swapped))
            if f1:
                print("      " + " ".join("%s=%s->%s" % (k, _fmt(f0.get(k) if f0 else None), _fmt(v))
                                          for k, v in f1.items()))
        for (i, w0, c0, f0) in after["weapons"][len(before["weapons"]):]:
            print("    slot %d: NEW %s %s" % (i, c0, f0))
        case = KNOWN_CASES.get((name, order))
        if case:
            metric = case[0]
            if metric in ("cooldown", "max_shots", "store_cap"):
                self.metric[(name, order)] = [f[metric] for (_, w, _, f) in after["weapons"] if f]
            else:
                self.metric[(name, order)] = []
                self.watch[tower] = (name, order, metric)
                self._update_lazy()
                print("    [swap29] known case %s %s: sampling %s; let the tower attack" % (name, order, metric))

    def aoe_enter(self, c):
        self.cur_aoe = c.reg("rdi")

    def in_range(self, c):
        k, self.cur_aoe = self.cur_aoe, None
        if not k:
            return
        ret = self.s.mem.ptr(c.reg("rsp"))
        f = self.s.target.ResolveLoadAddress(ret).GetFunction()
        if not f or "CAreaOfEffectTask::FireAt" not in (f.GetName() or ""):
            return
        t = self.s.tower_of_task(k)
        if t in self.watch and self.watch[t][2] == "aoe_range":
            self._sample(t, c.xmm_f32("xmm1"))

    def collision(self, c):
        p = c.reg("rdi")
        t = self.s.tower_of_task(p)
        if t not in self.watch or self.watch[t][2] != "pierce":
            return
        pid = (p, self.s.mem.u32(p + self.s.lay["PROJ"]["ID"]))
        if pid in self.seen_proj:
            return  # only the first collision shows the initial pierce
        self.seen_proj.add(pid)
        self._sample(t, self.s.mem.crypt_i32(p + self.s.lay["PROJ"]["PIERCE"], self.s.key("int")))

    def results(self):
        out = []
        if not self.log:
            return ["no upgrade observed"]
        votes = {}
        for (name, order), vals in self.metric.items():
            metric, what, pred = KNOWN_CASES[(name, order)]
            if not vals:
                out.append("%s %s: %s not observed (tower did not attack?)" % (name, order, what))
                continue
            v = max(vals) if metric in ("pierce", "aoe_range") else vals[0]
            ok = [pol for pol, want in pred.items() if abs(float(v) - float(want)) < 1e-3 * max(1.0, abs(want))]
            out.append("%s %s: %s = %s (all observed: %s) -> consistent with %s"
                       % (name, order, what, _fmt(v), sorted(set(_fmt(x) for x in vals)), ok or "NONE of the policies"))
            if pred:
                votes[(name, order)] = set(ok)
        if votes:
            common = set.intersection(*votes.values()) if votes else set()
            out.append("upgrade_swap_replay consistent with all observed cases: %s (sim default: rebuild_file_order)"
                       % (sorted(common) or "NONE"))
        out.append("%d upgrades logged (full before/after weapon tables above)" % len(self.log))
        return out


def _fmt(v):
    if isinstance(v, float):
        return "%.6g" % v
    return str(v)


CHECK_CLASSES = {"swap29": Swap29Check, "grid": GridCheck, "bloonstore": BloonStoreCheck,
                 "child_spacing": ChildSpacingCheck, "ray_radii": RayRadiiCheck, "boost_tick": BoostTickCheck}


if __name__ == "__main__":
    sys.exit(outer_main(sys.argv[1:]))
