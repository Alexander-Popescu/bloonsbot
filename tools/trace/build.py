"""Build the trace recorder dylib (x86_64, for the Rosetta-translated BTDB-Steam process).

Usage:
  PYTHONHASHSEED=0 python3 tools/venv_run.py <worktree> tools/trace/build.py [--regen] [--trace-dir DIR] [--matchmaking-mode]

Steps:
1. (--regen) re-run gen_layout.py: statically re-verify every offset against the binary copy and rewrite
   btdb_layout.h / btdb_layout.json. Without --regen the committed header is used.
2. clang++ -arch x86_64 -dynamiclib recorder.cpp -lz -lobjc -framework CoreFoundation
   -> tools/trace/build/btdb_recorder.dylib
3. Check the result: architecture, exported constructor, linked libraries.
4. Write the mode file tools/trace/build/btdb_recorder.mode: ``default``, or ``matchmaking`` with
   ``--matchmaking-mode`` (live-armed: ``-DBTDB_MATCHMAKING_MODE=1``, the build that honours
   ``BTDB_TRACE_ALLOW_ONLINE=matchmaking``; docs/ground_truth/RUNBOOK.md section 0). The file is removed before the
   compile and written only after a build whose checks pass, so a failed build leaves no mode file
   (``launch_traced.py --allow-matchmaking`` then refuses).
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
#: live-armed: which recorder build the dylib is (``default`` / ``matchmaking``; launch_traced.py reads it)
MODE_FILE = os.path.join(OUT_DIR, "btdb_recorder.mode")


def repo_game_data(rel: str) -> str:
    """``<repo root>/game_data/<rel>`` for the first directory above this file holding ``pyproject.toml`` where it
    exists (worktrees under ``<main checkout>/wt/`` use the main checkout's git-ignored copy), else the nearest
    root's."""
    roots, d = [], HERE
    while True:
        if os.path.isfile(os.path.join(d, "pyproject.toml")):
            roots.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    roots = roots or [REPO]
    for r in roots:
        if os.path.exists(os.path.join(r, "game_data", rel)):
            return os.path.join(r, "game_data", rel)
    return os.path.join(roots[0], "game_data", rel)


#: absolute at build time (it is compiled into the dylib); $BLOONSIM_TRACES overrides
DEFAULT_TRACE_DIR = os.environ.get("BLOONSIM_TRACES") or repo_game_data("traces")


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
    ap.add_argument("--matchmaking-mode", action="store_true",
                    help="build with -DBTDB_MATCHMAKING_MODE=1 (honours BTDB_TRACE_ALLOW_ONLINE=matchmaking: the bot's "
                         "own live online match stays armed with input; RUNBOOK section 0) and write the mode file "
                         "'matchmaking'")
    a = ap.parse_args()

    if a.regen:
        r = run([sys.executable, os.path.join(HERE, "gen_layout.py")])
        if r.returncode != 0:
            print("gen_layout.py failed: not building")
            return 1
    os.makedirs(OUT_DIR, exist_ok=True)
    if os.path.exists(MODE_FILE):  # a failed build must not leave the previous build's mode behind
        os.remove(MODE_FILE)
    mode = "matchmaking" if a.matchmaking_mode else "default"
    cmd = ["xcrun", "clang++", "-arch", "x86_64", "-std=c++17", "-dynamiclib", "-fvisibility=hidden",
           "-Wall", "-Wextra", "-Wno-unused-parameter", "-mmacosx-version-min=10.13",
           "-O0" if a.debug else "-O2", "-g" if a.debug else "-DNDEBUG",
           f'-DBTDB_DEFAULT_TRACE_DIR="{a.trace_dir}"',
           f"-DBTDB_MATCHMAKING_MODE={1 if a.matchmaking_mode else 0}",
           "-I", HERE, os.path.join(HERE, "recorder.cpp"), "-lz", "-lobjc", "-framework", "CoreFoundation",
           "-o", DYLIB]
    r = run(cmd)
    if r.returncode != 0:
        print("BUILD FAILED")
        return 1
    ok = True
    info = run(["xcrun", "lipo", "-archs", DYLIB])
    ok &= info.stdout.strip() == "x86_64"
    libs = run(["xcrun", "otool", "-L", DYLIB])
    # btv-inproc: libobjc + CoreFoundation for the input drain (the game links both; AppKit classes are looked up at
    # run time with objc_getClass, so AppKit itself is not linked)
    ok &= all(n in libs.stdout for n in ("libz", "libc++", "libobjc", "CoreFoundation"))
    ctor = run(["xcrun", "otool", "-l", DYLIB], quiet=True)
    ok &= "__mod_init_func" in ctor.stdout or "__init_offsets" in ctor.stdout
    if ok:
        with open(MODE_FILE, "w") as f:
            f.write(mode + "\n")
    print(("OK " if ok else "CHECK FAILED ") + DYLIB + (f" (mode {mode}: {MODE_FILE})" if ok else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
