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
    # [fix-place] FireAt only sets the remove flag (+0x184): the victims leave after their own Process in TOWERS
    assert {t.id for t in sim.side.towers.values() if t.flags.get("sold")} == {bomb.id, ice.id, dart.id}
    assert set(sim.side.towers) == {sm.id, edge.id, bomb.id, ice.id, dart.id}
    assert not any(ws.enabled for ws in sm.weapons if ws is not None)
    n = _anim_ticks()
    sim.step(1)
    assert set(sim.side.towers) == {sm.id, edge.id}
    sim.step(n - 2)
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


def _temple(sim, gd):  # noqa: ANN001
    sm = _place(sim, gd, "SuperMonkey", 200.0, 200.0, 1700.0)
    for _ in range(3):
        T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 0, 0.0)
    return sm


def test_sacrificed_tower_processes_once_more_then_leaves(gd):
    """CSacrificeTask::FireAt sets +0x184 (0x1004847cb) on the local player's field; CTowerManager::Process removes
    the victim after its own Process (0x10016dede), in the same TOWERS pass, also when it stands before the Temple."""
    sim = F.Sim(gd)
    bomb = _place(sim, gd, "BombTower", 200.0, 180.0, 2000.0)  # before the Temple in the tower vector
    sm = _temple(sim, gd)
    ice = _place(sim, gd, "IceTower", 200.0, 250.0, 500.0)
    seen = []
    orig = T.process_tower

    def spy(side, gd_, ctx, t):  # noqa: ANN001
        seen.append(t.id)
        return orig(side, gd_, ctx, t)

    T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 0, 100000.0)
    assert bomb.flags.get("sold") and ice.flags.get("sold") and bomb.flags.get("unsellable")
    T.process_tower = spy
    try:
        sim.step(1)
    finally:
        T.process_tower = orig
    assert bomb.id in seen and ice.id in seen
    assert set(sim.side.towers) == {sm.id}


def test_spectator_mirror_keeps_the_victim_until_the_sold_event(gd):
    """A spectator's mirror (CGameScreen+0x308 == -1 never equals the task's player): FireAt counts the victim and
    clears +0x145 but sets no remove flag; SOpponentSoldATower (network event 16, @0x10021c7e4: +0x184 = 1) does,
    i.e. the SellTower input the trace deriver emits one latency later."""
    ms = F.make_state()
    from dataclasses import replace

    ms.config = replace(ms.config, spectator=True)
    sim = F.Sim(gd, ms)
    sm = _temple(sim, gd)
    bomb = _place(sim, gd, "BombTower", 230.0, 200.0, 2000.0)
    T.apply_upgrade(sim.side, gd, sim.ctx(), sm, 0, 100000.0)
    assert bomb.flags.get("unsellable") and not bomb.flags.get("sold")
    assert not [e for e in sim.ms.events.events if e.data.get("sacrificed")]
    sim.step(2)
    assert bomb.id in sim.side.towers
    bomb.flags["sold"] = True  # what the SellTower (event 16) input does
    sim.step(1)
    assert set(sim.side.towers) == {sm.id}
    # the Temple's bonus still counts the victim: Explosion 2000 > 1500 -> slot 11 after the animation
    sim.step(_anim_ticks())
    assert sm.weapons[11] is not None and sm.weapons[11].enabled
