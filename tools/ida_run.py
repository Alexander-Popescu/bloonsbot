"""Static analysis of the game executable with IDA Pro (idat in autonomous batch mode, IDC scripts + Hex-Rays batch).

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/ida_run.py [--db NAME] <command> [args]

`--db NAME` works on game_data/ida/NAME.i64 (copied from BTDB-Steam.i64 on first use) with outputs in out_NAME/.

Commands:
  init                  create game_data/ida/BTDB-Steam.i64 from the executable (read-only input) as a detached idat;
                        log in game_data/ida/init.log; returns at once
  status                whether the database exists and the analysis has finished
  find <text>           names (mangled or demangled) and byte strings containing <text> (case-sensitive)
  decomp <name|0xaddr> [--asm]   decompiled C (and disassembly) to game_data/ida/out/<name>.c, first 200 lines printed
  xrefs <name|0xaddr>   code and data references to the address
  vtable <class>        virtual functions of a class from its Itanium vtable (__ZTV symbol)
  size <0xaddr|text>... start, size in bytes (all chunks) and name of the function holding each address, and of every
                        function whose name (mangled or demangled) contains a text
  callees <name|0xaddr|@file>... [--depth N]   functions called (direct calls, tail jumps, calls through a pointer in
                        data) from the roots, breadth-first to depth N (default 1), each listed once as
                        "depth address size name"; under each function walked, its direct callees as "-> <addr>",
                        and its calls through [reg+disp] or a register as "virtual +0xNN at <addr>" (offset of the
                        loaded slot) or "indirect <reg> at <addr>"
  cat-ida <relpath> [text]   print a file of the IDA installation (only lines containing text);  ls-ida <relpath>

IDAPython is not configured in this IDA installation (Python3TargetDLL unset; setting it writes the user's IDA
registry), so each query is a generated IDC script run by `idat -A -S`, and decompilation uses the Hex-Rays batch
option `-Ohexrays:-nosave:-new:<out>:<func>`. The database is opened, queried and closed by every call.
"""
from __future__ import annotations

import os
import subprocess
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

IDC_LIB = r'''#include <idc.idc>
static w(f, s) { fprintf(f, "%s\n", s); }
static nm(ea) {
  auto n = get_name(ea), d = demangle_name(n, get_inf_attr(INF_SHORT_DEMNAMES));
  if (value_is_string(d)) return n + "  " + d;
  return n;
}
static fnm(ea) { auto s = get_func_attr(ea, FUNCATTR_START); if (s == BADADDR) return "?"; return sprintf("%a ", s) + nm(s); }
static cend(s, c) {  // end of the chunk at c of the function at s (get_fchunk_attr answers BADADDR in this build)
  auto h = c, e;
  if (c == s) return get_func_attr(s, FUNCATTR_END);
  while (h != BADADDR && get_func_attr(h, FUNCATTR_START) == s) { e = get_item_end(h); h = next_head(h, BADADDR); }
  return e;
}
static fsize(s) {
  auto c, n = 0;
  for (c = first_func_chunk(s); c != BADADDR; c = next_func_chunk(s, c)) n = n + cend(s, c) - c;
  return n;
}
static ea_of(f, s) {
  auto ea, i, n, d, hit = BADADDR, cnt = 0;
  if (substr(s, 0, 2) == "0x") return xtol(substr(s, 2, -1));
  ea = get_name_ea_simple(s);
  if (ea != BADADDR) return ea;
  for (i = get_next_func(0); i != BADADDR; i = get_next_func(i)) {
    n = get_name(i); d = demangle_name(n, get_inf_attr(INF_SHORT_DEMNAMES));
    if (strstr(n, s) >= 0 || (value_is_string(d) && strstr(d, s) >= 0)) {
      cnt++; hit = i;
      if (cnt <= 200) w(f, sprintf("  %a ", hit) + nm(hit));
    }
  }
  if (cnt == 1) return hit;
  w(f, sprintf("%d names match ", cnt) + s);
  return BADADDR;
}
'''

IDC_JOBS = {
    "init": r'''w(f, "''' + DONE + '''");''',
    "find": r'''
  auto i, n, d, ea;
  for (i = get_next_func(0); i != BADADDR; i = get_next_func(i)) {
    n = get_name(i); d = demangle_name(n, get_inf_attr(INF_SHORT_DEMNAMES));
    if (strstr(n, ARG) >= 0 || (value_is_string(d) && strstr(d, ARG) >= 0)) w(f, sprintf("func %a ", i) + nm(i));
  }
  ea = find_binary(get_inf_attr(INF_MIN_EA), SEARCH_DOWN | SEARCH_CASE, "\"" + ARG + "\"");
  while (ea != BADADDR) {
    i = get_item_head(ea);
    d = get_strlit_contents(i, -1, STRTYPE_C);
    if (!value_is_string(d)) d = "";
    w(f, sprintf("str  %a item %a ", ea, i) + d);
    ea = find_binary(ea + 1, SEARCH_DOWN | SEARCH_CASE, "\"" + ARG + "\"");
  }''',
    "resolve": r'''
  auto ea = ea_of(f, ARG), s, e, h;
  if (ea != BADADDR) {
    s = get_func_attr(ea, FUNCATTR_START);
    if (s == BADADDR) w(f, sprintf("no function at %a", ea));
    else {
      w(f, sprintf("FUNC 0x%x", s));
      if (ASM) {
        e = get_func_attr(s, FUNCATTR_END);
        for (h = s; h != BADADDR && h < e; h = next_head(h, e)) w(f, sprintf("%a  ", h) + generate_disasm_line(h, 0));
      }
    }
  }''',
    "xrefs": r'''
  auto ea = ea_of(f, ARG), x;
  if (ea != BADADDR) {
    for (x = get_first_cref_to(ea); x != BADADDR; x = get_next_cref_to(ea, x)) w(f, sprintf("code %a in ", x) + fnm(x));
    for (x = get_first_dref_to(ea); x != BADADDR; x = get_next_dref_to(ea, x)) w(f, sprintf("data %a in ", x) + fnm(x) + "  " + nm(get_item_head(x)));
  }''',
    "size": r'''
  auto t = create_array("st"), k = 0, rest = ARG, tok, i, j, n, d, s;
  if (t == -1) { delete_array(get_array_id("st")); t = create_array("st"); }
  while (rest != "") {
    i = strstr(rest, ",");
    if (i < 0) { tok = rest; rest = ""; } else { tok = substr(rest, 0, i); rest = substr(rest, i + 1, -1); }
    if (substr(tok, 0, 2) != "0x") { set_array_string(t, k, tok); k++; continue; }
    s = get_func_attr(xtol(substr(tok, 2, -1)), FUNCATTR_START);
    if (s == BADADDR) w(f, "no function at " + tok);
    else w(f, sprintf("0x%x %d ", s, fsize(s)) + nm(s));
  }
  if (k) for (i = get_next_func(0); i != BADADDR; i = get_next_func(i)) {
    n = get_name(i); d = demangle_name(n, get_inf_attr(INF_SHORT_DEMNAMES)); if (!value_is_string(d)) d = "";
    for (j = 0; j < k; j++) {
      tok = get_array_element(AR_STR, t, j);
      if (strstr(n, tok) >= 0 || strstr(d, tok) >= 0) { w(f, sprintf("0x%x %d ", i, fsize(i)) + nm(i)); break; }
    }
  }
  delete_array(t);''',
    "callees": r'''
  auto q, dq, n = 0, k = 0, rest = ARG, tok, i, ea, s, dep, c, e, h, x, t, ts, m, o, p, j, virt;
  q = get_array_id("cq"); if (q != -1) delete_array(q); q = create_array("cq");
  dq = get_array_id("cd"); if (dq != -1) delete_array(dq); dq = create_array("cd");
  while (rest != "") {
    i = strstr(rest, ",");
    if (i < 0) { tok = rest; rest = ""; } else { tok = substr(rest, 0, i); rest = substr(rest, i + 1, -1); }
    ea = ea_of(f, tok);
    if (ea == BADADDR) continue;
    s = get_func_attr(ea, FUNCATTR_START);
    if (s == BADADDR || get_hash_long(q, sprintf("%x", s)) == 1) continue;
    set_hash_long(q, sprintf("%x", s), 1); set_array_long(q, n, s); set_array_long(dq, n, 0); n++;
  }
  while (k < n) {
    s = get_array_element(AR_LONG, q, k); dep = get_array_element(AR_LONG, dq, k); k++;
    w(f, sprintf("%d 0x%x %d ", dep, s, fsize(s)) + nm(s));
    if (dep >= DEPTH) continue;
    virt = "";
    for (c = first_func_chunk(s); c != BADADDR; c = next_func_chunk(s, c)) {
      e = cend(s, c);
      for (h = c; h != BADADDR && h < e; h = next_head(h, e)) {
        if (!is_code(get_full_flags(h))) continue;
        j = 0;
        for (x = get_first_fcref_from(h); x != BADADDR; x = get_next_fcref_from(h, x)) {
          j = 1; ts = get_func_attr(x, FUNCATTR_START);
          if (ts == BADADDR || ts == s) continue;
          if (strstr(virt, sprintf("-> 0x%x\n", ts)) < 0) virt = virt + sprintf("    -> 0x%x\n", ts);
          if (get_hash_long(q, sprintf("%x", ts)) == 1) continue;
          set_hash_long(q, sprintf("%x", ts), 1); set_array_long(q, n, ts); set_array_long(dq, n, dep + 1); n++;
        }
        m = print_insn_mnem(h);
        if (j || (m != "call" && m != "jmp")) continue;
        o = get_operand_type(h, 0);
        if (o == o_displ || o == o_phrase) virt = virt + sprintf("    virtual +0x%x at 0x%x\n", get_operand_value(h, 0), h);
        else if (o == o_mem) {
          t = get_qword(get_operand_value(h, 0)); ts = get_func_attr(t, FUNCATTR_START);
          if (ts == BADADDR) virt = virt + sprintf("    indirect mem 0x%x at 0x%x\n", get_operand_value(h, 0), h);
          else if (ts != s && strstr(virt, sprintf("-> 0x%x\n", ts)) < 0) virt = virt + sprintf("    -> 0x%x\n", ts);
          if (ts != BADADDR && ts != s && get_hash_long(q, sprintf("%x", ts)) != 1) {
            set_hash_long(q, sprintf("%x", ts), 1); set_array_long(q, n, ts); set_array_long(dq, n, dep + 1); n++;
          }
        } else if (o == o_reg) {
          t = ""; p = prev_head(h, c); j = 0;
          while (p != BADADDR && j < 8) {
            if (print_operand(p, 0) == print_operand(h, 0)) {
              if (print_insn_mnem(p) == "mov" && (get_operand_type(p, 1) == o_displ || get_operand_type(p, 1) == o_phrase))
                t = sprintf("+0x%x", get_operand_value(p, 1));
              break;
            }
            p = prev_head(p, c); j++;
          }
          if (t != "") virt = virt + "    virtual " + t + sprintf(" at 0x%x\n", h);
          else virt = virt + "    indirect " + print_operand(h, 0) + sprintf(" at 0x%x\n", h);
        }
      }
    }
    if (virt != "") fprintf(f, "%s", virt);
  }
  delete_array(q); delete_array(dq);''',
    "vtable": r'''
  auto ea = get_name_ea_simple("__ZTV" + sprintf("%d", strlen(ARG)) + ARG), i, q;
  if (ea == BADADDR) w(f, "no __ZTV symbol for " + ARG);
  else {
    w(f, sprintf("vtable %a", ea));
    for (i = 0; i < 400; i++) {
      q = get_qword(ea + 16 + 8 * i);
      if (q != 0 && get_func_attr(q, FUNCATTR_START) == BADADDR) break;
      w(f, sprintf("  [%d] +0x%x %a ", i, 8 * i, q) + nm(q));
    }
  }''',
}


def _idc_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _idat(target: Path, extra: list[str], log: Path, script: Path | None, detach: bool = False) -> None:
    cmd = [str(IDA_DIR / "idat"), "-A", f"-L{log}", *extra, *([f'-S"{script}"'] if script else []), str(target)]
    env = dict(os.environ, TVHEADLESS="1")
    if detach:
        with open(log, "ab") as fh:
            p = subprocess.Popen(cmd, env=env, stdout=fh, stderr=fh, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"idat started, pid {p.pid}; log {log}")
        return
    if log.exists():
        log.unlink()
    r = subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                       timeout=560)
    if r.returncode:
        print(f"idat exit {r.returncode}; {log}:")
        print("\n".join(log.read_text(errors="replace").splitlines()[-30:]) if log.exists() else "(no log)")


def _job(name: str, arg: str, out: Path, asm: bool = False, target: Path | None = None, detach: bool = False,
         depth: int = 0) -> None:
    target = target or DB  # DB as set by --db at call time (a default argument would bind the shared database)
    script = OUT / "job.idc"
    script.write_text(IDC_LIB + "static main() {\n  auto f = fopen(" + _idc_str(str(out)) + ', "w");\n'
                      f"  auto ARG = {_idc_str(arg)}, ASM = {int(asm)}, DEPTH = {depth};\n  auto_wait();\n"
                      + "  {" + IDC_JOBS[name] + "\n  }\n  fclose(f);\n  qexit(0);\n}\n")
    if out.exists():
        out.unlink()
    log = DB_DIR / "init.log" if name == "init" else OUT / "query.log"
    _idat(target, ["-c", f"-o{DB}"] if name == "init" else [], log, script, detach)  # -c: replace an old database


def _show(path: Path) -> list[str]:
    if not path.exists():
        print(f"no output written: see {OUT / 'query.log'}")
        return []
    lines = path.read_text(errors="replace").splitlines()
    print(f"{path} ({len(lines)} lines)")
    print("\n".join(lines[:200]))
    return lines


def main() -> None:
    global DB, OUT
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    if a[0] == "--db":  # a private copy of the database and its own output folder, so several callers can query at once
        main_db = DB
        DB, OUT, a = DB_DIR / f"{a[1]}.i64", DB_DIR / f"out_{a[1]}", a[2:]
        if not DB.exists() and main_db.exists():
            import shutil
            shutil.copyfile(main_db, DB)
    cmd, args = a[0], a[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    if cmd == "cat-ida":
        lines = (IDA_DIR / args[0]).read_text(errors="replace").splitlines()
        print("\n".join(f"{i + 1}: {s}" for i, s in enumerate(lines) if len(args) < 2 or args[1] in s))
        return
    if cmd == "ls-ida":
        print("\n".join(sorted(p.name for p in (IDA_DIR / args[0]).iterdir())))
        return
    if cmd == "init":
        _job("init", "", DB_DIR / "init.out", target=EXE, detach=True)
        return
    if cmd == "status":
        out = DB_DIR / "init.out"
        print(f"database {DB}: {'exists' if DB.exists() else 'missing'}")
        print("analysis finished" if out.exists() and DONE in out.read_text() else "analysis not finished")
        log = DB_DIR / "init.log"
        if log.exists():
            print("init.log tail:\n" + "\n".join(log.read_text(errors="replace").splitlines()[-8:]))
        return
    if not DB.exists():
        sys.exit(f"no database {DB}: run init")
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in args[0])[:120]
    if cmd in ("callees", "size"):  # several arguments in one run; a long list can come from a file as @path (one per line)
        depth = int(args[args.index("--depth") + 1]) if "--depth" in args else 1
        roots = [s for i, s in enumerate(args) if s != "--depth" and (i == 0 or args[i - 1] != "--depth")]
        roots = [r for s in roots for r in (Path(s[1:]).read_text().split() if s.startswith("@") else [s])]
        out = OUT / f"{cmd}_{safe}.txt"
        _job(cmd, ",".join(roots), out, depth=depth)
        _show(out)
        return
    if cmd != "decomp":
        out = OUT / f"{cmd}_{safe}.txt"
        _job(cmd, args[0], out)
        _show(out)
        return
    addrs = [s for s in args if s != "--asm"]
    text = ""
    if all(s.lower().startswith("0x") for s in addrs) and "--asm" not in args:
        func = ":".join(addrs)  # several function addresses: one Hex-Rays run, one file
    else:
        res = OUT / f"{safe}.resolve.txt"
        _job("resolve", args[0], res, asm="--asm" in args)
        text = res.read_text(errors="replace") if res.exists() else ""
        func = next((s[5:] for s in text.splitlines() if s.startswith("FUNC ")), None)
    if func is None:
        _show(res)
        return
    c = OUT / f"{safe}.c"
    if c.exists():
        c.unlink()
    _idat(DB, [f"-Ohexrays:-nosave:-new:{c}:{func}"], OUT / "query.log", None)
    if "--asm" in args and c.exists():
        with open(c, "a") as fh:
            fh.write("\n// ---- disassembly\n" + "\n".join(s for s in text.splitlines() if not s.startswith("FUNC ")) + "\n")
    _show(c)


if __name__ == "__main__":
    main()
