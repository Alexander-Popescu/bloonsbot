"""Static analysis of the game executable with IDA Pro (idat in autonomous batch mode).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/ida_run.py <command> [args]

Commands:
  init                  create game_data/ida/BTDB-Steam.i64 from the executable (read-only input) as a detached idat;
                        log in game_data/ida/init.log; returns at once
  status                whether the database exists and the analysis has finished
  find <text>           functions / names / strings containing <text> (case-insensitive)
  decomp <name|0xaddr> [--asm]   decompiled C (and disassembly) to game_data/ida/out/<name>.c, first 200 lines printed
  xrefs <name|0xaddr>   references to the address
  vtable <class>        virtual functions of a class from its Itanium RTTI vtable
  cat-ida <relpath>     print a file of the IDA installation;  ls-ida <relpath>  list a folder of it

Each query opens the existing database with idat -A and runs this same file inside IDA (the job is passed in the
environment variable IDA_RUN_JOB), which writes its answer to a file that the outer process prints.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

IDA_DIR = Path("/Applications/IDA Professional 9.4.app/Contents/MacOS")
EXE = Path("/Users/alex/Library/Application Support/Steam/steamapps/common/Bloons TD Battles/BTDB-Steam.app/"
           "Contents/MacOS/BTDB-Steam")
_HERE = Path(__file__).resolve()
_MAIN = _HERE.parents[3] if _HERE.parents[2].name == "wt" else _HERE.parents[1]
DB_DIR = _MAIN / "game_data" / "ida"
DB = DB_DIR / "BTDB-Steam.i64"
OUT = DB_DIR / "out"
DONE = "IDA_RUN: analysis finished"


# ---------------------------------------------------------------- inside IDA
def _inside(job: dict) -> None:
    import ida_auto, ida_bytes, ida_funcs, ida_lines, ida_name, ida_pro, idautils, idc
    out = []
    ida_auto.auto_wait()

    def ea_of(s: str) -> int:
        if s.lower().startswith("0x"):
            return int(s, 16)
        ea = ida_name.get_name_ea(idc.BADADDR, s)
        if ea != idc.BADADDR:
            return ea
        hits = [(e, n) for e, n in idautils.Names() if s in n or s in (idc.demangle_name(n, 0) or "")]
        if len(hits) == 1:
            return hits[0][0]
        out.append(f"{len(hits)} names match {s!r}:")
        out.extend(f"  {e:#x} {n}  {idc.demangle_name(n, 0) or ''}" for e, n in hits[:200])
        return idc.BADADDR

    def fname(ea: int) -> str:
        n = ida_funcs.get_func_name(ea) or ""
        return f"{n}  {idc.demangle_name(n, 0) or ''}".strip()

    cmd, args = job["cmd"], job["args"]
    if cmd == "init":
        out.append(DONE)
    elif cmd == "find":
        t = args[0].lower()
        for e, n in idautils.Names():
            d = idc.demangle_name(n, 0) or ""
            if t in n.lower() or t in d.lower():
                out.append(f"name {e:#x} {n}  {d}")
        for s in idautils.Strings():
            v = str(s)
            if t in v.lower():
                out.append(f"str  {s.ea:#x} {v[:200]!r}")
    elif cmd == "decomp":
        ea = ea_of(args[0])
        if ea != idc.BADADDR:
            f = ida_funcs.get_func(ea)
            if f is None:
                out.append(f"no function at {ea:#x}")
            else:
                out.append(f"// {f.start_ea:#x} {fname(f.start_ea)}")
                try:
                    import ida_hexrays
                    if not ida_hexrays.init_hexrays_plugin():
                        out.append("// decompiler not available")
                    else:
                        out.append(str(ida_hexrays.decompile(f.start_ea)))
                except Exception as e:  # decompilation failure is reported, the disassembly still printed
                    out.append(f"// decompile failed: {e}")
                if "--asm" in args:
                    out.append("\n// ---- disassembly")
                    for h in idautils.FuncItems(f.start_ea):
                        out.append(f"{h:#x}  {ida_lines.tag_remove(idc.generate_disasm_line(h, 0))}")
    elif cmd == "xrefs":
        ea = ea_of(args[0])
        if ea != idc.BADADDR:
            for x in idautils.XrefsTo(ea):
                out.append(f"{x.frm:#x} type={x.type} in {fname(x.frm)}")
    elif cmd == "vtable":
        c = args[0]
        mangled = f"{len(c)}{c}"
        ea = ida_name.get_name_ea(idc.BADADDR, f"__ZTV{mangled}")
        if ea == idc.BADADDR:  # find the typeinfo-name string, its typeinfo, then the vtable pointing at it
            for s in idautils.Strings():
                if str(s) == mangled:
                    for ti in idautils.DataRefsTo(s.ea):
                        for vt in idautils.DataRefsTo(ti - 8):
                            if ida_bytes.get_qword(vt - 8) == 0:
                                ea = vt - 8
            if ea == idc.BADADDR:
                out.append(f"no vtable for {c}")
        if ea != idc.BADADDR:
            out.append(f"vtable {ea:#x}")
            p = ea + 16
            for i in range(400):
                q = ida_bytes.get_qword(p + 8 * i)
                if ida_funcs.get_func(q) is None and q != 0:
                    break
                out.append(f"  [{i}] +{8 * i:#x} {q:#x} {fname(q)}")
    Path(job["out"]).write_text("\n".join(out) + "\n")
    ida_pro.qexit(0)


# ---------------------------------------------------------------- outside
def _idat(job: dict, target: Path, extra: list[str], log: Path, detach: bool):
    import subprocess
    env = dict(os.environ, TVHEADLESS="1", IDA_RUN_JOB=json.dumps(job))
    cmd = [str(IDA_DIR / "idat"), "-A", f"-L{log}", *extra, f'-S"{_HERE}"', str(target)]
    if detach:
        with open(log, "ab") as fh:
            p = subprocess.Popen(cmd, env=env, stdout=fh, stderr=fh, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"idat started, pid {p.pid}; log {log}")
        return
    r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                       timeout=560)
    if r.returncode:
        print(f"idat exit {r.returncode}; log {log}:")
        print(log.read_text(errors="replace")[-3000:] if log.exists() else r.stdout.decode(errors="replace")[-3000:])


def main() -> None:
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    cmd, args = a[0], a[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    if cmd == "cat-ida":
        print((IDA_DIR / args[0]).read_text(errors="replace"))
    elif cmd == "ls-ida":
        print("\n".join(sorted(p.name for p in (IDA_DIR / args[0]).iterdir())))
    elif cmd == "init":
        out = DB_DIR / "init.out"
        _idat({"cmd": "init", "args": [], "out": str(out)}, EXE, [f"-o{DB}"], DB_DIR / "init.log", detach=True)
    elif cmd == "status":
        out = DB_DIR / "init.out"
        print(f"database {DB}: {'exists' if DB.exists() else 'missing'}")
        print("analysis finished" if out.exists() and DONE in out.read_text() else "analysis not finished")
        log = DB_DIR / "init.log"
        if log.exists():
            print("init.log tail:\n" + "\n".join(log.read_text(errors="replace").splitlines()[-15:]))
    else:
        if not DB.exists():
            sys.exit(f"no database {DB}: run init")
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (args[0] if args else cmd))[:120]
        out = OUT / (f"{safe}.c" if cmd == "decomp" else f"{cmd}_{safe}.txt")
        if out.exists():
            out.unlink()
        _idat({"cmd": cmd, "args": args, "out": str(out)}, DB, [], OUT / "query.log", detach=False)
        if out.exists():
            lines = out.read_text(errors="replace").splitlines()
            print(f"{out} ({len(lines)} lines)")
            print("\n".join(lines[:200]))
        else:
            print(f"no output written; see {OUT / 'query.log'}")


if os.environ.get("IDA_RUN_JOB"):  # run by idat -S (IDAPython may not set __name__ to "__main__")
    _inside(json.loads(os.environ["IDA_RUN_JOB"]))
elif __name__ == "__main__":
    main()
