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


def test_precheck_refusal_names_the_refused_action(gd, cfull, monkeypatch):
    """A native PlaceTower due in the same tick as a refused UpgradeTower (Apprentice 1/3 -> 1/4, LaunchAircraft): the Python
    tick is attributed to the UpgradeTower, not to the placement (the CI streams' 'PlaceTower <native type>
    (lifecycle not native or no map mask)' entries were such ticks); a placement of a type outside the set is still
    named, and an UpgradeTower of an unknown id is not a refusal."""
    from bloonsim import fast
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.match.match import Match

    from .helpers import zoo_state

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    # [package 3] Bomb x/4 (TimerFire) is native now: Apprentice 1/3 -> 1/4 (LaunchAircraft) is the refused upgrade
    ms = zoo_state(gd, "py", ("MonkeyApprentice", "DartMonkey", "TackTower"), tiers=4)
    bomb = next(t.id for t in ms.sides[0].towers.values()
                if t.type_name == "MonkeyApprentice" and tuple(t.upgrade_seq).count(1) == 3)
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    assert r.is_native, r.fallback_reason
    # an unknown tower id (rejected natively) next to a native placement: no Python tick
    for p, a in ((1, PlaceTower("DartMonkey", 60.0, 200.0)), (0, UpgradeTower(99999, 0))):
        m.submit(p, [a])
        r.submit(p, a)
    m.step(2)
    r.step(2)
    assert r.digest() == m.digest() and r.python_ticks == 0, r.fallback_counts
    for p, a in ((1, PlaceTower("DartMonkey", 120.0, 160.0)), (0, UpgradeTower(bomb, 1))):
        m.submit(p, [a])
        r.submit(p, a)
    m.step(1)
    r.step(1)
    assert r.digest() == m.digest()
    labels = [k.label for k in r.fallback_counts]
    assert len(labels) == 1 and labels[0].startswith("action: UpgradeTower (the upgraded spec"), labels


#: [package 3] action ticks the C++ engine knowingly leaves to Python (one tick each, digests still compared every
#: tick): a Temple upgrade whose sacrifice would remove a status-applying tower (GoneTower; fs_actions.cpp
#: sacrifice_unsafe) or the upgrade of a Temple whose sacrifice removed weapon slots
KNOWN_ACTION_TICKS = ("action: UpgradeTower to a Temple whose sacrifice would remove a status-applying tower",
                      "action: UpgradeTower of a Temple whose sacrifice removed weapon slots")
#: ... and what follows such a tick: the sacrificed status towers' projectiles (their GoneTower) run on Python until
#: they expire (package 1's support check, as after a sale); accepted only in a run with a known action tick
KNOWN_FOLLOW_ON = ("task: projectile of a removed tower with StatusEffect tasks",)


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey",
                                   "DartMonkey", "DartlingGun", "GlueGunner", "HeliPilot", "MonkeyAce",
                                   "MonkeyApprentice", "MonkeyBuccaneer", "MonkeyEngineer", "MonkeySub",
                                   "MonkeyVillage", "MortarTower", "NinjaMonkey", "SniperMonkey", "SpikeFactory",
                                   "SuperMonkey", "TackTower"])
def test_digest_sweep(gd, cfull, tool, tower, monkeypatch):
    """Every compiling sequence of ``tower``: digest-equal every tick (1200 ticks, park + a rotating other map, the
    native actions) with no Python tick, or only known one-tick action fallbacks (``KNOWN_ACTION_TICKS``: "equal
    with N known Python action ticks") and their ``KNOWN_FOLLOW_ON`` ticks; a divergence, an error or any other
    fallback fails."""
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    cv = tool.compile_verdicts(gd, [tower])[tower]
    res = tool.sweep_tower(gd, tower, cv, 1200, 1, None, False)
    bad = {s: x["v"] for s, x in res["seqs"].items() if x["v"] not in ("eq", "py", "py-mix")}
    assert not bad, (bad, [(r["map"], r.get("solo"), r["verdict"], r.get("tick"), r.get("error"), r.get("fallback"))
                           for r in res["runs"] if r["verdict"] != "eq"][:6])
    known = follow = 0
    for r in res["runs"]:
        if r["verdict"] == "eq":
            continue
        assert r["verdict"] == "py", (r["map"], r.get("solo"), r["verdict"], r.get("tick"), r.get("error"))
        acts = sum(n for k, n in r["fallback"].items() if k.startswith(KNOWN_ACTION_TICKS))
        other = {k: n for k, n in r["fallback"].items()
                 if not k.startswith(KNOWN_ACTION_TICKS) and not (acts and k.startswith(KNOWN_FOLLOW_ON))}
        assert not other, (r["map"], r.get("solo"), other)
        assert sum(r["fallback"].values()) == r["python_ticks"], r["fallback"]
        known += acts
        follow += r["python_ticks"] - acts
    if known:
        print(f"{tower}: digest-equal with {known} known Python action ticks (+{follow} follow-on ticks)")
    assert len(res["seqs"]) == sum(v["v"] == "ok" for v in cv["seqs"].values())
