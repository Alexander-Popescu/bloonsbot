"""Build the C++ hot-loop extension ``bloonsim._ccore`` with the system clang (no pip packages needed).

    python tools/build_core.py [--debug] [--check-only] [--only ccore|full] [--allow-toolchain-drift]
                               [--pin-toolchain]

Output: ``bloonsim/_ccore<EXT_SUFFIX>`` next to ``bloonsim/core.py`` (git-ignored). The flags keep float32 arithmetic
bit-identical to the numpy/Python reference: ``-ffp-contract=off`` (no FMA contraction of ``a*b+c``) and no
fast-math. After linking, the script disassembles the library and fails if any fused multiply-add instruction made it
in (arm64 ``fmadd/fmsub/fnmadd/fnmsub/fmla/fmls``, x86 ``vfmadd*/vfmsub*/vfnmadd*``).

[C7] Toolchain pin: ``bloonsim/cpp/TOOLCHAIN.json`` records the compiler family and major version (from
``<cxx> --version``, run by this script), the exact flag set and the Python / numpy versions of the reference
platform. Every build compares against it and fails on a compiler-major / family / flag / platform drift unless
``--allow-toolchain-drift`` (a loud warning; the drift is recorded in ``_cfull.BUILD_INFO`` and in the ``import ok``
line); a different exact compiler, Python or numpy version is a warning. ``--pin-toolchain`` rewrites the pin from
the installed compiler (do that only when this machine's compiler is deliberately changed, then re-run the
digest-equality gates). The full-tick module is compiled through ``bloonsim/cpp/full/module_stamp.cpp`` (the unity
build plus ``BUILD_INFO``: compiler, flags, versions, expected ABI, sha256 of the sources, the pin verdict). After the
import test the script checks that each module exports the ABI its Python side expects (``bloonsim/core.py`` /
``bloonsim/fast/__init__.py``).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim import toolchain as tc  # noqa: E402  (standard library only; no extension import)

SRC = ROOT / "bloonsim" / "cpp" / "ccore.cpp"
OUT = ROOT / "bloonsim" / ("_ccore" + (sysconfig.get_config_var("EXT_SUFFIX") or ".so"))
#: [perf] the full-tick engine (bloonsim/cpp/full, a unity build): bloonsim._cfull
FULL_UNITY = ROOT / "bloonsim" / "cpp" / "full" / "fullsim.cpp"
#: [C7] what is compiled: the unity build plus the BUILD_INFO stamp
FULL_SRC = ROOT / "bloonsim" / "cpp" / "full" / "module_stamp.cpp"
FULL_OUT = ROOT / "bloonsim" / ("_cfull" + (sysconfig.get_config_var("EXT_SUFFIX") or ".so"))
#: the Python files holding the ABI each module must export
ABI_SOURCES = {"bloonsim._ccore": ROOT / "bloonsim" / "core.py", "bloonsim._cfull": ROOT / "bloonsim" / "fast" / "__init__.py"}

FMA_RE = re.compile(r"\b(fn?madd|fn?msub|fmla|fmls|vfn?madd\w*|vfn?msub\w*)\b", re.IGNORECASE)
STAMP_DEFINE = "BLOONSIM_BUILD_INFO"


def compiler() -> str:
    for c in (os.environ.get("CXX"), "clang++", "c++"):
        if c and shutil.which(c):
            return c
    sys.exit("no C++ compiler found (clang++)")


def build(debug: bool, src: Path = SRC, out: Path = OUT, numpy_inc: bool = True, defines: list[str] | None = None,
          cxx: str | None = None) -> None:
    import numpy as np

    inc = sysconfig.get_paths()["include"]
    cmd = [cxx or compiler(), *tc.build_flags(debug), f"-I{inc}"]
    if numpy_inc:
        cmd.append(f"-I{np.get_include()}")
    cmd += list(defines or [])
    cmd += [str(src), "-o", str(out)]
    print(" ".join(f"-D{STAMP_DEFINE}=<stamp>" if c.startswith(f"-D{STAMP_DEFINE}=") else c for c in cmd))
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


def smoke(name: str = "bloonsim._ccore", out: Path | None = None, drift: str = "", built: bool = True) -> None:
    """Import the module, check it exports the ABI its Python side expects (and, for ``_cfull``, its BUILD_INFO)."""
    import importlib

    mod = importlib.import_module(name)
    abi = getattr(mod, "ABI", None)
    want = tc.read_expected_abi(ABI_SOURCES[name]) if name in ABI_SOURCES else None
    if want is not None and abi != want:
        if built and out is not None and out.is_file():
            out.unlink()
        sys.exit(f"{name} exports ABI {abi}, but {ABI_SOURCES[name].relative_to(ROOT)} expects ABI {want}: bump both "
                 "together (library removed)" if built else
                 f"{name} exports ABI {abi}, but {ABI_SOURCES[name].relative_to(ROOT)} expects ABI {want}: rebuild")
    extra = ""
    if name == "bloonsim._cfull":
        raw = getattr(mod, "BUILD_INFO", None)
        if raw is None:
            extra = "; no BUILD_INFO (built before C7: rebuild)"
        else:
            info = json.loads(raw)
            extra = f"; {info.get('family')} {info.get('major')}, toolchain {info.get('toolchain')}"
            if built and info.get("sources_sha256") != tc.sources_sha256():
                sys.exit(f"{name}: BUILD_INFO source hash differs from the sources (a source changed during the build)")
            why = tc.stale_reason(getattr(mod, "__file__", None), info)
            if why:
                extra += f"; {why}"
    if drift:
        extra += f"; TOOLCHAIN DRIFT ALLOWED: {drift}"
    print(f"import ok: {name} ABI {abi}{extra}")


def _banner(lines: list[str]) -> None:
    bar = "!" * 100
    print(bar)
    for ln in lines:
        print(f"!! {ln}")
    print(bar, flush=True)


def check_toolchain(cxx: str, debug: bool, allow_drift: bool, check_only: bool) -> tuple[dict, str]:
    """Compare the installed toolchain with the pin; returns (current toolchain, drift text or "")."""
    cur = tc.current_toolchain(cxx, debug)
    hard, soft = tc.compare(tc.load_pin(), cur, debug)
    c = cur["compiler"]
    print(f"toolchain: {c['version_line']} ({c['family']} {c['major']}); python {cur['python']}, numpy "
          f"{cur['numpy']}; pin {'ok' if not hard else 'DRIFT'}")
    for s in soft:
        print(f"toolchain warning: {s}")
    drift = "; ".join(hard)
    if hard and not check_only:
        if not allow_drift:
            sys.exit("toolchain drift against bloonsim/cpp/TOOLCHAIN.json:\n  " + "\n  ".join(hard)
                     + "\nthe C++ engine is only verified bit-identical with the pinned compiler and flags. Use the "
                       "pinned toolchain, or --allow-toolchain-drift (recorded in the build), or --pin-toolchain once "
                       "the new compiler is deliberately the reference (then re-run tests/fast and tests/ci).")
        _banner(["TOOLCHAIN DRIFT ALLOWED (--allow-toolchain-drift): this build is NOT the pinned toolchain", *hard,
                 "digest equality with the Python reference is unverified for this build"])
    return cur, drift


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--only", choices=("ccore", "full"), default=None, help="build one of the two extensions")
    ap.add_argument("--allow-toolchain-drift", action="store_true",
                    help="build even if the compiler major version / flags differ from bloonsim/cpp/TOOLCHAIN.json")
    ap.add_argument("--pin-toolchain", action="store_true",
                    help="rewrite bloonsim/cpp/TOOLCHAIN.json from the installed compiler, then build")
    ap.add_argument("--profile", action="store_true",
                    help="[C4a] _cfull only: compile the FS_PROFILE phase / kernel timers (_cfull.prof_reset / "
                         "prof_table); a measuring build, never for training")
    ap.add_argument("--sample", action="store_true",
                    help="[C4b] _cfull only: the FS_PROFILE build without the scope timers (counters and the SIGPROF "
                         "sampler _cfull.prof_sample / prof_samples only), so samples are not skewed by the clocks")
    a = ap.parse_args()
    if a.sample:
        a.profile = True
    cxx = compiler()
    if a.pin_toolchain:
        pin = tc.make_pin(tc.current_toolchain(cxx, False))
        tc.TOOLCHAIN_JSON.write_text(json.dumps(pin, indent=1) + "\n")
        print(f"pinned {tc.TOOLCHAIN_JSON.relative_to(ROOT)}: {pin['compiler']['version_line']}")
    cur, drift = check_toolchain(cxx, a.debug, a.allow_toolchain_drift, a.check_only)
    if a.only in (None, "ccore"):
        if not a.check_only:
            build(a.debug, cxx=cxx)
        check_no_fma()
        smoke("bloonsim._ccore", OUT, drift if not a.check_only else "", built=not a.check_only)
    if a.only in (None, "full"):
        if not a.check_only:
            verdict = "pinned" if not drift else f"DRIFT: {drift}"
            if a.profile:
                verdict += "; FS_PROFILE timers"
            info = tc.build_info(cur, abi=tc.read_expected_abi(ABI_SOURCES["bloonsim._cfull"]),
                                 verdict=verdict, debug=a.debug,
                                 sources_hash=tc.sources_sha256(),
                                 built=datetime.datetime.now().isoformat(timespec="seconds"))
            stamp = tc.c_string_define(STAMP_DEFINE, json.dumps(info, sort_keys=True, separators=(",", ":")))
            defines = [stamp] + (["-DFS_PROFILE"] if a.profile else []) + (["-DFS_PROF_NOTIMERS"] if a.sample else [])
            build(a.debug, FULL_SRC, FULL_OUT, numpy_inc=False, defines=defines, cxx=cxx)
        check_no_fma(FULL_OUT)
        smoke("bloonsim._cfull", FULL_OUT, drift if not a.check_only else "", built=not a.check_only)


if __name__ == "__main__":
    main()
