"""Static consistency of the game-side tooling (offline): generated layout, lldb check references, CLI smoke."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools" / "trace"
BINARY = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/bin/BTDB-Steam")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_generated_layout_matches_gen_layout():
    gl = _load("gen_layout", TOOLS / "gen_layout.py")
    js = json.loads((TOOLS / "btdb_layout.json").read_text(encoding="utf-8"))
    assert js["layout"] == gl.LAYOUT
    assert js["functions"] == gl.FUNCTIONS and js["data"] == gl.DATA_SYMBOLS
    assert {e["name"] for e in js["evidence"]} == {n for n, *_ in gl.EVIDENCE}
    header = (TOOLS / "btdb_layout.h").read_text(encoding="utf-8")
    for grp, d in gl.LAYOUT.items():
        for k, v in d.items():
            assert f"static const uint32_t {grp}_{k} = {v:#x};" in header


def test_lldb_checks_reference_known_sites():
    src = (TOOLS / "lldb_checks.py").read_text(encoding="utf-8")
    js = json.loads((TOOLS / "btdb_layout.json").read_text(encoding="utf-8"))
    ev = {e["name"] for e in js["evidence"]}
    for name in re.findall(r'ev\["([\w.]+)"\]', src):
        assert name in ev, name
    for prefix in re.findall(r'\.F\("([^"]+)"\)', src):
        assert any(k.startswith(prefix) for k in js["functions"]), prefix
    for grp, key in re.findall(r'lay\["(\w+)"\]\["(\w+)"\]', src):
        assert key in js["layout"][grp], (grp, key)
    for kind in re.findall(r'key\("([\w ]+)"\)', src):
        assert f"CCryptStoreXORStaticRandKey<{kind}>::s_Key" in js["data"], kind


def test_lldb_checks_outer_cli_lists_checks():
    r = subprocess.run([sys.executable, str(TOOLS / "lldb_checks.py"), "--list"], capture_output=True, text=True)
    assert r.returncode == 0 and "swap29" in r.stdout and "boost_tick" in r.stdout


@pytest.mark.skipif(not BINARY.exists(), reason="game binary copy not present")
def test_offsets_verify_statically_against_the_binary():
    r = subprocess.run([sys.executable, str(TOOLS / "gen_layout.py"), "--check-only"], capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"(\d+)/\1 static checks passed", r.stdout), r.stdout
