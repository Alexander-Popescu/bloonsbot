"""The all-tower coverage sweep (``tools/sweep_towers.py``, PERFORMANCE.md §9.11).  [perf]

* fast: the compile / refuse verdict of every tower type at every upgrade sequence equals the committed table
  ``tests/fast/sweep_verdicts.json`` (regenerate with ``tools/sweep_towers.py --write-verdicts``), so a package that
  unlocks or breaks a tier shows up as a diff of that file;
* fast: the sweep-verified tower types (``static.PACKAGE9_TOWER_TYPES``) are in the native set and their refused tiers
  still fall back per tower;
* slow: the whole digest sweep (every compiling sequence of every loadout tower, both fields, park + another map,
  placements / upgrades / abilities / targeting through the native actions, digests every tick).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "sweep_towers.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("_sweep_towers_tool", _TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_sweep_towers_tool"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


def test_compile_verdicts_unchanged(gd, cfull, tool):
    """Every tower type x upgrade sequence: compiles / refused with the same reason as the committed table."""
    want = json.loads(tool.VERDICTS_PATH.read_text())
    got = tool.verdict_table(tool.compile_verdicts(gd))
    if got != want:
        lines = []
        for name in sorted(set(got) | set(want)):
            g, w = got.get(name, {}), want.get(name, {})
            for why in sorted(set(g) | set(w)):
                a, b = set(g.get(why, ())), set(w.get(why, ()))
                if a != b:
                    lines.append(f"{name} [{why}]: +{sorted(a - b)[:8]} -{sorted(b - a)[:8]}")
        pytest.fail("compile verdicts changed (python tools/sweep_towers.py --write-verdicts, then re-run the digest "
                    "sweep for the unlocked tiers):\n" + "\n".join(lines[:40]))


def test_tower_types_cover_the_data(gd, cfull, tool):
    """The sweep lists every tower type of the data (from the data, not a fixed list), with its category."""
    types = tool.tower_types(gd)
    assert set(types) == set(gd.towers)
    assert {n for n, i in types.items() if i["category"] == "loadout"} == set(gd.player_towers)
    cat = {n: i["category"] for n, i in types.items()}
    assert cat["MonkeyEngineerSentry"] == "subtower" and cat["AcePlane"] == "aircraft"
    assert cat["HeliPilotAircraft"] == "aircraft" and cat["SupplyDropPlane"] == "launched"


def test_sweep_verified_types_are_native(gd, cfull, tool):
    """static.PACKAGE9_TOWER_TYPES joins bridge.NATIVE_TOWER_TYPES; each of them has compiling sequences and its
    refused tiers (if any) still fall back with a structured spec reason."""
    from bloonsim.fast import bridge, static

    assert static.PACKAGE9_TOWER_TYPES <= bridge.NATIVE_TOWER_TYPES
    cv = tool.compile_verdicts(gd, sorted(static.PACKAGE9_TOWER_TYPES))
    for name in static.PACKAGE9_TOWER_TYPES:
        vs = cv[name]["seqs"]
        assert any(v["v"] == "ok" for v in vs.values()), name
        for s, v in vs.items():
            if v["v"] != "ok":
                seq = tuple(int(c) for c in s)
                r = bridge.spec_reason(gd, name, seq)
                assert r is not None and r.kind == "spec" and r.startswith(f"{name}{seq}"), (name, s)


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey",
                                   "DartMonkey", "DartlingGun", "GlueGunner", "HeliPilot", "MonkeyAce",
                                   "MonkeyApprentice", "MonkeyBuccaneer", "MonkeySub", "MonkeyVillage", "MortarTower",
                                   "NinjaMonkey", "SniperMonkey", "SuperMonkey", "TackTower"])
def test_digest_sweep(gd, cfull, tool, tower, monkeypatch):
    """Every compiling sequence of ``tower``: digest-equal every tick with no Python tick (1200 ticks, park + a
    rotating other map, the native actions)."""
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    cv = tool.compile_verdicts(gd, [tower])[tower]
    res = tool.sweep_tower(gd, tower, cv, 1200, 1, None, False)
    bad = {s: x["v"] for s, x in res["seqs"].items() if x["v"] != "eq"}
    assert not bad, (bad, [(r["map"], r.get("solo"), r["verdict"], r.get("tick"), r.get("error"), r.get("fallback"))
                           for r in res["runs"] if r["verdict"] != "eq"][:6])
    assert len(res["seqs"]) == sum(v["v"] == "ok" for v in cv["seqs"].values())
