"""Build the C++ hot-loop extension ``bloonsim._ccore`` with the system clang (no pip packages needed).

    python tools/build_core.py [--debug] [--check-only]

Output: ``bloonsim/_ccore<EXT_SUFFIX>`` next to ``bloonsim/core.py`` (git-ignored). The flags keep float32 arithmetic
bit-identical to the numpy/Python reference: ``-ffp-contract=off`` (no FMA contraction of ``a*b+c``) and no
fast-math. After linking, the script disassembles the library and fails if any fused multiply-add instruction made it
in (arm64 ``fmadd/fmsub/fnmadd/fnmsub/fmla/fmls``, x86 ``vfmadd*/vfmsub*/vfnmadd*``).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "bloonsim" / "cpp" / "ccore.cpp"
OUT = ROOT / "bloonsim" / ("_ccore" + (sysconfig.get_config_var("EXT_SUFFIX") or ".so"))
#: [perf] the full-tick engine (bloonsim/cpp/full, a unity build): bloonsim._cfull
FULL_SRC = ROOT / "bloonsim" / "cpp" / "full" / "fullsim.cpp"
FULL_OUT = ROOT / "bloonsim" / ("_cfull" + (sysconfig.get_config_var("EXT_SUFFIX") or ".so"))

FMA_RE = re.compile(r"\b(fn?madd|fn?msub|fmla|fmls|vfn?madd\w*|vfn?msub\w*)\b", re.IGNORECASE)


def compiler() -> str:
    for c in (os.environ.get("CXX"), "clang++", "c++"):
        if c and shutil.which(c):
            return c
    sys.exit("no C++ compiler found (clang++)")


def build(debug: bool, src: Path = SRC, out: Path = OUT, numpy_inc: bool = True, profile: bool = False) -> None:
    import numpy as np

    inc = sysconfig.get_paths()["include"]
    cmd = [compiler(), "-std=c++17", "-O0" if debug else "-O2", "-g" if debug else "-DNDEBUG",
           "-ffp-contract=off", "-fno-fast-math", "-fno-unsafe-math-optimizations", "-fPIC", "-Wall",
           "-Wno-unused-function", "-fvisibility=hidden", f"-I{inc}"]
    if profile:  # [C4a] _cfull phase / kernel timers (prof_reset / prof_table); never for training builds
        cmd.append("-DFS_PROFILE")
    if numpy_inc:
        cmd.append(f"-I{np.get_include()}")
    cmd += [str(src), "-o", str(out)]
    if sys.platform == "darwin":
        cmd[1:1] = ["-bundle", "-undefined", "dynamic_lookup"]
    else:
        cmd[1:1] = ["-shared"]
    print(" ".join(cmd))
    tmp = out.with_suffix(out.suffix + ".tmp")
    cmd[cmd.index(str(out))] = str(tmp)
    r = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    if r.returncode != 0:
        sys.exit(f"build failed ({r.returncode})")
    os.replace(tmp, out)
    print(f"built {out.relative_to(ROOT)}")


def check_no_fma(out: Path = OUT) -> None:
    tool = shutil.which("otool") or shutil.which("objdump")
    if tool is None:
        print("no disassembler found; FMA check skipped")
        return
    args = [tool, "-tV", str(out)] if tool.endswith("otool") else [tool, "-d", str(out)]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"disassembly failed; FMA check skipped: {r.stderr.strip()[:200]}")
        return
    hits = [ln.strip() for ln in r.stdout.splitlines() if FMA_RE.search(ln)]
    if hits:
        print("\n".join(hits[:20]))
        out.unlink()
        sys.exit(f"FMA instructions found ({len(hits)}); refusing to keep the library")
    print(f"FMA check ok ({len(r.stdout.splitlines())} lines disassembled)")


def smoke(name: str = "bloonsim._ccore") -> None:
    sys.path.insert(0, str(ROOT))
    import importlib

    mod = importlib.import_module(name)
    print(f"import ok: {name} ABI {mod.ABI}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--only", choices=("ccore", "full"), default=None, help="build one of the two extensions")
    ap.add_argument("--profile", action="store_true",
                    help="_cfull only: compile the FS_PROFILE phase / kernel timers (_cfull.prof_reset / prof_table)")
    a = ap.parse_args()
    if a.only in (None, "ccore"):
        if not a.check_only:
            build(a.debug)
        check_no_fma()
        smoke()
    if a.only in (None, "full"):
        if not a.check_only:
            build(a.debug, FULL_SRC, FULL_OUT, numpy_inc=False, profile=a.profile)
        check_no_fma(FULL_OUT)
        smoke("bloonsim._cfull")


if __name__ == "__main__":
    main()
