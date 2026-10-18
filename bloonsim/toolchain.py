"""[C7] The pinned C++ toolchain of the native extensions and the build stamp of ``bloonsim._cfull``.

Standard library only and free of extension imports, so ``tools/build_core.py`` can use it before the freshly built
module is imported and ``bloonsim.fast`` can use it while loading the extension.

* ``bloonsim/cpp/TOOLCHAIN.json`` (the pin): the compiler family and major version, the exact flag set, and the
  Python / numpy versions of the reference platform (this machine; cross-platform bit identity is not a goal).
  ``tools/build_core.py`` compares every build against it and refuses a compiler-major or flag drift unless
  ``--allow-toolchain-drift``; ``--pin-toolchain`` rewrites it from the installed compiler.
* ``_cfull.BUILD_INFO`` (the stamp, a JSON string compiled into the module): compiler, flags, versions, the expected
  ABI, the sha256 of the sources and the pin verdict. ``bloonsim.fast.extension_problem()`` reports a build whose
  sources changed after it was built (newer mtime and a different source hash) as stale.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

PKG = Path(__file__).resolve().parent
TOOLCHAIN_JSON = PKG / "cpp" / "TOOLCHAIN.json"
FULL_DIR = PKG / "cpp" / "full"
SOURCE_SUFFIXES = (".cpp", ".h", ".hpp", ".inc")

#: flag groups of tools/build_core.py (the build command is link + std + opt + common, in this order)
STD_FLAGS = ["-std=c++17"]
RELEASE_FLAGS = ["-O2", "-DNDEBUG"]
DEBUG_FLAGS = ["-O0", "-g"]
COMMON_FLAGS = ["-ffp-contract=off", "-fno-fast-math", "-fno-unsafe-math-optimizations", "-fPIC", "-Wall",
                "-Wno-unused-function", "-fvisibility=hidden"]


def link_flags() -> list[str]:
    return ["-bundle", "-undefined", "dynamic_lookup"] if sys.platform == "darwin" else ["-shared"]


def build_flags(debug: bool = False) -> list[str]:
    """The semantic flag set of a build (no include paths, sources, outputs or the BUILD_INFO define)."""
    return link_flags() + STD_FLAGS + (DEBUG_FLAGS if debug else RELEASE_FLAGS) + COMMON_FLAGS


def platform_tag() -> str:
    return f"{sys.platform}-{platform.machine()}"


# ---- sources -----------------------------------------------------------------------------------------------------

def full_sources(root: Path = FULL_DIR) -> list[Path]:
    """Every source of the full-tick unity build (``bloonsim/cpp/full``), sorted by name."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix in SOURCE_SUFFIXES)


def sources_sha256(files: list[Path] | None = None) -> str:
    h = hashlib.sha256()
    for p in (full_sources() if files is None else files):
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


# ---- compiler ----------------------------------------------------------------------------------------------------

def parse_compiler_version(text: str) -> dict[str, Any]:
    """``clang++ --version`` output -> ``{"version_line", "family", "major", "version", "target"}``."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    if first.startswith("Apple clang"):
        family = "Apple clang"
    elif "clang" in first:
        family = "clang"
    elif "g++" in first or "gcc" in first.lower() or "GCC" in first:
        family = "gcc"
    else:
        family = first.split(" version")[0] or "unknown"
    m = re.search(r"version (\d+)(?:\.(\d+))?(?:\.(\d+))?", first) or re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", first)
    major = int(m.group(1)) if m else None
    version = ".".join(g for g in (m.groups() if m else ()) if g)
    target = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("Target:")), "")
    return {"version_line": first, "family": family, "major": major, "version": version, "target": target}


def compiler_version(cxx: str) -> dict[str, Any]:
    r = subprocess.run([cxx, "--version"], capture_output=True, text=True)
    info = parse_compiler_version(r.stdout or r.stderr)
    info["command"] = Path(cxx).name
    return info


def numpy_version() -> str:
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        return ""
    return str(np.__version__)


def current_toolchain(cxx: str, debug: bool = False) -> dict[str, Any]:
    return {"compiler": compiler_version(cxx), "flags": build_flags(debug), "python": platform.python_version(),
            "numpy": numpy_version(), "platform": platform_tag()}


# ---- the pin -----------------------------------------------------------------------------------------------------

def load_pin(path: Path = TOOLCHAIN_JSON) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text())


def make_pin(cur: dict[str, Any]) -> dict[str, Any]:
    c = cur["compiler"]
    return {
        "about": "[C7] Pinned toolchain of bloonsim/_ccore and bloonsim/_cfull (this machine is the reference "
                 "platform). tools/build_core.py fails when the compiler family / major version or the flags differ "
                 "(override: --allow-toolchain-drift, recorded in _cfull.BUILD_INFO); --pin-toolchain rewrites this "
                 "file. python / numpy / compiler version are recorded, a difference there is a warning.",
        "compiler": {"command": c.get("command", ""), "family": c["family"], "major": c["major"],
                     "version": c["version"], "version_line": c["version_line"], "target": c["target"]},
        "flags": {"link": link_flags(), "std": STD_FLAGS, "release": RELEASE_FLAGS, "debug": DEBUG_FLAGS,
                  "common": COMMON_FLAGS},
        "python": cur["python"],
        "numpy": cur["numpy"],
        "platform": cur["platform"],
    }


def pinned_flags(pin: dict[str, Any], debug: bool = False) -> list[str]:
    f = pin.get("flags", {})
    return list(f.get("link", [])) + list(f.get("std", [])) + list(f.get("debug" if debug else "release", [])) \
        + list(f.get("common", []))


def compare(pin: dict[str, Any] | None, cur: dict[str, Any], debug: bool = False) -> tuple[list[str], list[str]]:
    """(hard drifts: compiler family / major, flags, platform; soft differences: exact compiler version, Python,
    numpy). No pin: one hard problem."""
    if pin is None:
        return [f"no toolchain pin ({TOOLCHAIN_JSON.relative_to(PKG.parent)}); run tools/build_core.py "
                "--pin-toolchain"], []
    hard, soft = [], []
    pc, cc = pin.get("compiler", {}), cur["compiler"]
    if pc.get("family") != cc.get("family"):
        hard.append(f"compiler family {cc.get('family')!r} != pinned {pc.get('family')!r}")
    if pc.get("major") != cc.get("major"):
        hard.append(f"compiler major version {cc.get('major')} != pinned {pc.get('major')} "
                    f"({cc.get('version_line')!r} vs {pc.get('version_line')!r})")
    want = pinned_flags(pin, debug)
    if cur["flags"] != want:
        extra = [f for f in cur["flags"] if f not in want]
        missing = [f for f in want if f not in cur["flags"]]
        hard.append(f"flags differ from the pin (extra {extra}, missing {missing}"
                    + (", order" if not extra and not missing else "") + ")")
    if pin.get("platform") and pin["platform"] != cur["platform"]:
        hard.append(f"platform {cur['platform']} != pinned {pin['platform']}")
    if pc.get("version") and pc.get("version") != cc.get("version") and not hard:
        soft.append(f"compiler version {cc.get('version')} != pinned {pc.get('version')} (same major)")
    for k in ("python", "numpy"):
        if pin.get(k) and pin[k] != cur[k]:
            soft.append(f"{k} {cur[k]} != pinned {pin[k]}")
    return hard, soft


# ---- the stamp ---------------------------------------------------------------------------------------------------

def build_info(cur: dict[str, Any], *, abi: int | None, verdict: str, debug: bool, sources_hash: str,
               built: str) -> dict[str, Any]:
    c = cur["compiler"]
    return {"abi": abi, "compiler": c["version_line"], "family": c["family"], "major": c["major"],
            "flags": cur["flags"], "python": cur["python"], "numpy": cur["numpy"], "platform": cur["platform"],
            "debug": debug, "sources_sha256": sources_hash, "built": built, "toolchain": verdict}


def c_string_define(name: str, value: str) -> str:
    """``-DNAME="..."`` with ``value`` as a C string literal (for a subprocess argument list, no shell)."""
    esc = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'-D{name}="{esc}"'


def read_expected_abi(path: Path) -> int | None:
    """``ABI = N`` at the top level of a Python file (without importing it)."""
    m = re.search(r"^ABI\s*=\s*(\d+)", path.read_text(), re.MULTILINE)
    return int(m.group(1)) if m else None


def stale_reason(so_path: str | Path | None, info: dict[str, Any] | None,
                 sources: list[Path] | None = None) -> str | None:
    """Why the built library at ``so_path`` is older than its sources, or None: a source file has a newer mtime than
    the library AND (the stamp has no source hash, or the sources hash differently). A checkout / merge that only
    touched mtimes is not stale."""
    if not so_path:
        return None
    so = Path(so_path)
    if not so.is_file():
        return None
    files = full_sources() if sources is None else sources
    if not files:
        return None
    so_m = so.stat().st_mtime
    newer = [p for p in files if p.stat().st_mtime > so_m]
    if not newer:
        return None
    h = (info or {}).get("sources_sha256")
    if h and h == sources_sha256(files):
        return None
    names = ", ".join(p.name for p in newer[:4]) + (f" (+{len(newer) - 4} more)" if len(newer) > 4 else "")
    return f"stale build: {names} changed after {so.name} was built (run tools/build_core.py)"
