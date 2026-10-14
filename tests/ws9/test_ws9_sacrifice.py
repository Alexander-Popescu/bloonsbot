"""WS9: Temple of the Monkey God sacrifice (CSacrificeTask FireAt @0x100484556, EnableWeapons @0x10048499c; ES §6.1e)
on the real game data."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))

import ws3_fakes as F  # noqa: E402
from bloonsim.constants import DT  # noqa: E402
from bloonsim.engine import towers as T  # noqa: E402
from bloonsim.engine.tasks import snap_value  # noqa: E402
from bloonsim.engine.tasks.special import SACRIFICE_ANIM_TILL, sacrifice_level  # noqa: E402
from bloonsim.engine.weapons import with_fire_modifiers  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402

pytestmark = pytest.mark.needs_game_data


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


def _place(sim, gd, name, x, y, spent):  # noqa: ANN001
    return T.create_tower(sim.side, gd, sim.ctx(), name, x, y, owner=0, price_paid=spent)


def _anim_ticks() -> int:
    t, n = f32(0.0), 0
    while True:
        n += 1
        t = f32(t + f32(DT))
        if t >= SACRIFICE_ANIM_TILL:
            return n


def test_levels_are_strict():
    assert [sacrifice_level(v) for v in (0, 1, 1500, 1501, 4001, 30000, 30001)] == [-1, 0, 0, 1, 2, 3, 4]


def test_temple_sacrifice_end_to_end(gd):
    sim = F.Sim(gd)
    sm = _place(sim, gd, "SuperMonkey", 200.0, 200.0, 1700.0)
    bomb = _place(sim, gd, "BombTower", 230.0, 200.0, 2000.0)  # Explosion level 1 -> slot 11
    ice = _place(sim, gd, "IceTower", 200.0, 250.0, 500.0)  # Freeze level 0 -> slot 15
    # TempleSacrifice TargetRange 140 is read x 0.625 = 87.5 world units (ES §1.5)
    dart = _place(sim, gd, "DartMonkey", 200.0, 287.4, 30000.0)  # Sharp: 30000 is not > 30000 -> level 3, slot 28
    edge = _place(sim, gd, "DartMonkey", 287.5, 200.0, 50.0)  # d = 87.5: strict test keeps it
    for _ in range(3):
        T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 0, 0.0)
    T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 0, 100000.0)  # Temple: PlacementFiringSequence [9] fires
    assert set(sim.side.towers) == {sm.id, edge.id}
    assert not any(ws.enabled for ws in sm.weapons if ws is not None)
    n = _anim_ticks()
    sim.step(n - 1)
    assert not sm.weapons[7].enabled
    sim.step(1)
    on = [i for i, ws in enumerate(sm.weapons) if ws is not None and ws.enabled]
    assert on == [7, 11, 15, 28]
    assert all(sm.weapons[i] is None for i in range(9, 35) if i not in (11, 15, 28))
    snap = with_fire_modifiers((), sm.weapons[7])
    assert int(snap_value(snap, "Damage", 4)) == 4 + 2 + 1 + 4
    T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 1, 0.0)  # removed slots stay empty after a later upgrade
    assert sm.weapons[9] is None and sm.weapons[7].enabled
    assert (bomb.id, ice.id, dart.id) and len([e for e in sim.ms.events.events if e.data.get("sacrificed")]) == 3
