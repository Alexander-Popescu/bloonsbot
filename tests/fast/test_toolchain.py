"""[C7] The pinned C++ toolchain (``bloonsim/cpp/TOOLCHAIN.json``), the build stamp ``_cfull.BUILD_INFO`` and the
stale-build detection of ``bloonsim.fast.extension_problem`` (``bloonsim/toolchain.py``, ``tools/build_core.py``)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from bloonsim import toolchain as tc

_BUILD_CORE = Path(__file__).resolve().parents[2] / "tools" / "build_core.py"


@pytest.fixture(scope="module")
def pin():
    p = tc.load_pin()
    assert p is not None, "bloonsim/cpp/TOOLCHAIN.json is missing (tools/build_core.py --pin-toolchain)"
    return p


@pytest.fixture(scope="module")
def build_core():
    spec = importlib.util.spec_from_file_location("_build_core_tool", _BUILD_CORE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_pin_is_well_formed(pin):
    c = pin["compiler"]
    assert c["family"] and isinstance(c["major"], int) and c["version_line"]
    assert pin["python"] and pin["numpy"] and pin["platform"]
    # the flag groups the build script uses are the pinned ones (an edit of either one alone is a drift)
    assert tc.pinned_flags(pin) == tc.build_flags(False)
    assert tc.pinned_flags(pin, debug=True) == tc.build_flags(True)
    assert "-ffp-contract=off" in tc.build_flags() and "-fno-fast-math" in tc.build_flags()


def test_running_build_matches_the_pin(pin):
    from bloonsim import fast

    if not fast.available():
        pytest.skip(f"bloonsim._cfull is not usable: {fast.LOAD_ERROR}")
    info = fast.build_info()
    assert info, "bloonsim._cfull has no BUILD_INFO (built before C7): run tools/build_core.py"
    assert info["abi"] == fast.ABI == fast.lib.ABI
    assert (info["family"], info["major"]) == (pin["compiler"]["family"], pin["compiler"]["major"])
    assert info["flags"] == tc.pinned_flags(pin, info["debug"])
    assert info["toolchain"] == "pinned", info["toolchain"]
    assert info["platform"] == pin["platform"]
    assert info["sources_sha256"] == tc.sources_sha256(), "the sources changed after the build: tools/build_core.py"
    assert fast.extension_problem() is None


def test_installed_compiler_matches_the_pin(pin):
    cxx = os.environ.get("CXX") or "clang++"
    if shutil.which(cxx) is None:
        pytest.skip(f"no {cxx}")
    hard, _soft = tc.compare(pin, tc.current_toolchain(cxx))
    assert not hard, hard


def test_parse_compiler_version():
    a = tc.parse_compiler_version("Apple clang version 17.0.0 (clang-1700.6.3.2)\nTarget: arm64-apple-darwin25.5.0\n"
                                  "Thread model: posix\n")
    assert (a["family"], a["major"], a["version"], a["target"]) == ("Apple clang", 17, "17.0.0",
                                                                      "arm64-apple-darwin25.5.0")
    b = tc.parse_compiler_version("Homebrew clang version 19.1.7\nTarget: arm64-apple-darwin25.5.0\n")
    assert (b["family"], b["major"]) == ("clang", 19)
    g = tc.parse_compiler_version("g++ (GCC) 14.2.1 20240910\n")
    assert (g["family"], g["major"]) == ("gcc", 14)


def test_compare_flags_drift(pin):
    cur = {"compiler": dict(pin["compiler"]), "flags": tc.pinned_flags(pin), "python": pin["python"],
           "numpy": pin["numpy"], "platform": pin["platform"]}
    assert tc.compare(pin, cur) == ([], [])
    major = {**cur, "compiler": {**cur["compiler"], "major": pin["compiler"]["major"] + 1}}
    assert any("major" in h for h in tc.compare(pin, major)[0])
    fam = {**cur, "compiler": {**cur["compiler"], "family": "gcc"}}
    assert any("family" in h for h in tc.compare(pin, fam)[0])
    fma = {**cur, "flags": [f for f in cur["flags"] if f != "-ffp-contract=off"] + ["-ffast-math"]}
    hard = tc.compare(pin, fma)[0]
    assert len(hard) == 1 and "-ffast-math" in hard[0] and "-ffp-contract=off" in hard[0]
    soft = tc.compare(pin, {**cur, "numpy": "0.0.1", "compiler": {**cur["compiler"], "version": "17.9.9"}})
    assert soft[0] == [] and len(soft[1]) == 2
    assert tc.compare(None, cur)[0]  # no pin is a hard problem


def test_build_script_refuses_drift_unless_allowed(build_core, pin, monkeypatch, capsys):
    cxx = os.environ.get("CXX") or "clang++"
    if shutil.which(cxx) is None:
        pytest.skip(f"no {cxx}")
    bad = json.loads(json.dumps(pin))
    bad["compiler"]["major"] = pin["compiler"]["major"] - 1
    monkeypatch.setattr(build_core.tc, "load_pin", lambda path=None: bad)
    with pytest.raises(SystemExit) as e:
        build_core.check_toolchain(cxx, False, allow_drift=False, check_only=False)
    assert "toolchain drift" in str(e.value) and "major" in str(e.value)
    _cur, drift = build_core.check_toolchain(cxx, False, allow_drift=True, check_only=False)
    assert "major" in drift
    assert "TOOLCHAIN DRIFT ALLOWED" in capsys.readouterr().out
    monkeypatch.setattr(build_core.tc, "load_pin", lambda path=None: pin)
    assert build_core.check_toolchain(cxx, False, allow_drift=False, check_only=False)[1] == ""


def test_c_string_define():
    d = tc.c_string_define("X", json.dumps({"a": "b \\ c"}))
    assert d == '-DX="{\\"a\\": \\"b \\\\\\\\ c\\"}"'


def test_stale_reason_with_mtimes(tmp_path):
    src = tmp_path / "fs_x.cpp"
    so = tmp_path / "_cfull.so"
    src.write_text("int x;\n")
    so.write_bytes(b"\0")
    os.utime(so, (1_000_000, 1_000_000))
    os.utime(src, (1_000_100, 1_000_100))  # the source is newer than the library
    assert "stale build: fs_x.cpp" in tc.stale_reason(so, {}, [src])
    assert tc.stale_reason(so, {"sources_sha256": "0" * 64}, [src])  # changed contents
    assert tc.stale_reason(so, {"sources_sha256": tc.sources_sha256([src])}, [src]) is None  # only touched
    os.utime(src, (999_000, 999_000))
    assert tc.stale_reason(so, {}, [src]) is None  # older source
    assert tc.stale_reason(None, {}, [src]) is None


def test_extension_problem_reports_a_stale_build(gd, tmp_path, monkeypatch):
    """A source newer than the loaded library (monkeypatched source list and mtime) whose hash differs from the
    stamp: ``extension_problem`` is an ``extension`` FallbackReason and ``training_check`` refuses."""
    from bloonsim import fast
    from bloonsim.match.config import Loadout, MatchConfig

    if not fast.available():
        pytest.skip(f"bloonsim._cfull is not usable: {fast.LOAD_ERROR}")
    so_m = Path(fast.lib.__file__).stat().st_mtime
    src = tmp_path / "fs_new.cpp"
    src.write_text("// edited after the build\n")
    os.utime(src, (so_m + 60, so_m + 60))
    monkeypatch.setattr(tc, "full_sources", lambda root=None: [src])
    why = fast.extension_problem()
    assert why is not None and why.kind == "extension" and "stale build" in why.detail and "fs_new.cpp" in why.detail
    with pytest.raises(fast.NativeRequired) as e:
        fast.require_extension()
    assert e.value.reason.kind == "extension"
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))), seed=1)
    with pytest.raises(fast.NativeRequired) as e:
        fast.training_check(cfg, gd)
    assert any(r.kind == "extension" and "stale build" in r.detail for r in e.value.reasons)
    # touched but unchanged (the stamp's hash matches): not stale
    monkeypatch.setattr(fast, "build_info", lambda: {"sources_sha256": tc.sources_sha256([src])})
    assert fast.extension_problem() is None
    # older than the library: not stale
    monkeypatch.undo()
    monkeypatch.setattr(tc, "full_sources", lambda root=None: [src])
    os.utime(src, (so_m - 60, so_m - 60))
    assert fast.extension_problem() is None
