"""WS9: Engineer Overclock (COverclockTowerTask FireAt @0x10038caf4 / Process @0x10038cc7a; TowerTargetScreen
GetValidTowers @0x1004a193c) and the CApplyTowerModifierTask defaults it relies on (ES §6.1c)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))

import ws3_fakes as F  # noqa: E402
from bloonsim.engine import abilities  # noqa: E402
from bloonsim.engine import towers as T  # noqa: E402
from bloonsim.engine.towers import WeaponPhase  # noqa: E402
from bloonsim.match.actions import RejectReason  # noqa: E402


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


@pytest.fixture
def fgd():
    return F.FakeGD()


_OVERCLOCK = {"TargetRange": 195.0, "CooldownTime": 45.0, "FireDelayTime": 0.0, "ManuallyFired": True,
              "RequiresTargetToFire": False,
              "Tasks": [{"Type": "OverclockTask", "Tasks": [
                  {"Type": "TowerModifier", "Range": 20, "PriorityLevel": 3, "ReplacesPriorityLevel": True,
                   "Duration": 60, "Modifier": {"Cooldown": [0.5, 0]}}]}]}
_PLAIN = {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []}


def _setup(fgd):  # noqa: ANN001
    F.simple_tower(fgd, "Eng", _OVERCLOCK)
    F.simple_tower(fgd, "Dart", _PLAIN)
    sim = F.Sim(fgd)
    eng = T.create_tower(sim.side, fgd, sim.ctx(), "Eng", 50.0, 50.0, owner=0, price_paid=0.0)
    dart = T.create_tower(sim.side, fgd, sim.ctx(), "Dart", 400.0, 250.0, owner=0, price_paid=0.0)
    eng.weapons[0].phase = WeaponPhase.IDLE
    return sim, eng, dart


def _cooldown_pairs(t):  # noqa: ANN001
    return [m.values.get("Cooldown") for m in t.modifiers if "Cooldown" in m.values]


def test_no_target_cancels_without_cooldown(fgd):
    sim, eng, dart = _setup(fgd)
    r = abilities.use_ability(sim.ms, fgd, sim.ctx(), 0, eng.id, 0)
    assert r is RejectReason.INVALID_ARGUMENT and eng.weapons[0].phase == WeaponPhase.IDLE


def test_overclock_any_distance_and_enters_cooldown(fgd):
    sim, eng, dart = _setup(fgd)
    assert abilities.use_ability(sim.ms, fgd, sim.ctx(), 0, eng.id, 0, target_tower_id=dart.id) is None
    assert eng.weapons[0].phase == WeaponPhase.COOLDOWN
    assert _cooldown_pairs(dart) and not _cooldown_pairs(eng)


def test_overclock_self_spends_cooldown_without_effect(fgd):
    sim, eng, dart = _setup(fgd)
    assert abilities.use_ability(sim.ms, fgd, sim.ctx(), 0, eng.id, 0, target_tower_id=eng.id) is None
    assert eng.weapons[0].phase == WeaponPhase.COOLDOWN and not _cooldown_pairs(eng)
