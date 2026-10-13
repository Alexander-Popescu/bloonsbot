"""Build the trace recorder dylib (x86_64, for the Rosetta-translated BTDB-Steam process).

Usage:
  python3 -I tools/venv_run.py <worktree> tools/trace/build.py [--regen] [--trace-dir DIR]

Steps:
1. (--regen) re-run gen_layout.py: statically re-verify every offset against the binary copy and rewrite
   btdb_layout.h / btdb_layout.json. Without --regen the committed header is used.
2. clang++ -arch x86_64 -dynamiclib recorder.cpp -lz -> tools/trace/build/btdb_recorder.dylib
3. Check the result: architecture, exported constructor, linked libraries.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT_DIR = os.path.join(HERE, "build")
DYLIB = os.path.join(OUT_DIR, "btdb_recorder.dylib")
DEFAULT_TRACE_DIR = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces"


def run(args: list[str], quiet: bool = False) -> subprocess.CompletedProcess:
    print("$", " ".join(args))
    r = subprocess.run(args, capture_output=True, text=True)
    if r.stdout.strip() and not quiet:
        print(r.stdout.rstrip())
    if r.stderr.strip():
        print(r.stderr.rstrip())
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regen", action="store_true", help="re-verify offsets and regenerate btdb_layout.h first")
    ap.add_argument("--trace-dir", default=DEFAULT_TRACE_DIR, help="compiled-in default for BTDB_TRACE_DIR")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()

    if a.regen:
        r = run([sys.executable, os.path.join(HERE, "gen_layout.py")])
        if r.returncode != 0:
            print("gen_layout.py failed: not building")
            return 1
    os.makedirs(OUT_DIR, exist_ok=True)
    cmd = ["xcrun", "clang++", "-arch", "x86_64", "-std=c++17", "-dynamiclib", "-fvisibility=hidden",
           "-Wall", "-Wextra", "-Wno-unused-parameter", "-mmacosx-version-min=10.13",
           "-O0" if a.debug else "-O2", "-g" if a.debug else "-DNDEBUG",
           f'-DBTDB_DEFAULT_TRACE_DIR="{a.trace_dir}"',
           "-I", HERE, os.path.join(HERE, "recorder.cpp"), "-lz", "-o", DYLIB]
    r = run(cmd)
    if r.returncode != 0:
        print("BUILD FAILED")
        return 1
    ok = True
    info = run(["xcrun", "lipo", "-archs", DYLIB])
    ok &= info.stdout.strip() == "x86_64"
    libs = run(["xcrun", "otool", "-L", DYLIB])
    ok &= "libz" in libs.stdout and "libc++" in libs.stdout
    ctor = run(["xcrun", "otool", "-l", DYLIB], quiet=True)
    ok &= "__mod_init_func" in ctor.stdout or "__init_offsets" in ctor.stdout
    print(("OK " if ok else "CHECK FAILED ") + DYLIB)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
