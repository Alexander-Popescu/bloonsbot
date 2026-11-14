"""WS9: RestoreAmmo, EnableWeaponSlot, ChangeSubtaskEnabled from the binary (ES §6.1a).

* ``CRestoreAmmoTask::FireAt`` @0x100483ac4 / ``RestockWeapons`` @0x100483b5c (keys: Proxied +0x1d8, Amount +0x1dc,
  RoundRobin +0x1e0, SlotIndex +0x1e4 with has-SlotIndex +0x1e1; ReadTask 0x1000b28eb-0x1000b29d6).
* ``CEnableWeaponSlotTask::FireAt`` @0x1003c71da (SlotIndex +0x1dc, Enable +0x1d8 default true @0x1003c7100).
* ``CChangeSubtaskEnabledTask::FireAt`` @0x1003b1440 (ToEnable +0x1d8 / ToDisable +0x1f0 -> the weapon's
  ``CEnabledSubtaskFilter`` +0x90 via ``CWeapon::EnableTaskAtIndex`` @0x10036da0e / ``DisableTaskAtIndex``
  @0x10036da4a)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))

import ws3_fakes as F  # noqa: E402
from bloonsim.engine import tasks  # noqa: E402
from bloonsim.engine import towers as T  # noqa: E402
from bloonsim.engine.tasks import TaskContext  # noqa: E402


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


@pytest.fixture
def fgd():
    return F.FakeGD()


def _ammo_weapon(total):  # noqa: ANN001
    return {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "TotalAmmo": total, "Tasks": []}


def _tower(fgd, sim, weapons, name="G"):  # noqa: ANN001
    F.simple_tower(fgd, name, weapons[0], extra_weapons=weapons[1:])
    return T.create_tower(sim.side, fgd, sim.ctx(), name, 100.0, 100.0, owner=0, price_paid=0.0)


def _fire(sim, tw, node, slot=0):  # noqa: ANN001
    task = F.parse_task(node)
    tasks.run_task(task, TaskContext(side=sim.side, gd=sim.gd, ctx=sim.ctx(), owner_player=0, tower=tw,
                                     weapon_slot=slot, origin=(tw.x, tw.y)))


def _ammo(tw):  # noqa: ANN001
    return [ws.ammo for ws in tw.weapons]


def test_enable_weapon_slot_sets_the_slot_flag(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(5), _ammo_weapon(5)])
    tw.weapons[1].enabled = False
    _fire(sim, tw, {"Type": "EnableWeaponSlot", "SlotIndex": 1})
    assert tw.weapons[1].enabled is True
    _fire(sim, tw, {"Type": "EnableWeaponSlot", "SlotIndex": 1, "Enable": False})
    assert tw.weapons[1].enabled is False
    _fire(sim, tw, {"Type": "EnableWeaponSlot", "SlotIndex": 7})  # out of range: nothing
    assert [w.enabled for w in tw.weapons] == [True, False]


def test_restore_ammo_slot_index_only_below_max_and_uncapped(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(5), _ammo_weapon(10)])
    tw.weapons[1].ammo = 8
    _fire(sim, tw, {"Type": "RestoreAmmo", "SlotIndex": 1, "Amount": 6})
    assert tw.weapons[1].ammo == 14  # 8 < 10 -> += 6, no cap (RestockWeapons 0x100483bbf-0x100483bce)
    _fire(sim, tw, {"Type": "RestoreAmmo", "SlotIndex": 1, "Amount": 6})
    assert tw.weapons[1].ammo == 14  # 14 >= 10 -> nothing


def test_restore_ammo_round_robin_one_at_a_time(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(2), _ammo_weapon(2), _ammo_weapon(2)])
    for ws, a in zip(tw.weapons, (2, 0, 1)):
        ws.ammo = a
    _fire(sim, tw, {"Type": "RestoreAmmo", "Amount": 2, "RoundRobin": True})
    assert _ammo(tw) == [2, 1, 2]  # slot 0 full, slot 1 +1, slot 2 +1
    _fire(sim, tw, {"Type": "RestoreAmmo", "Amount": 5, "RoundRobin": True})
    assert _ammo(tw) == [2, 2, 2]  # stops once every slot is full


def test_restore_ammo_round_robin_starts_at_first_enabled_weapon(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(3), _ammo_weapon(3), _ammo_weapon(3)])
    for ws in tw.weapons:
        ws.ammo = 0
    tw.weapons[0].enabled = False
    _fire(sim, tw, {"Type": "RestoreAmmo", "Amount": 4, "RoundRobin": True})
    assert _ammo(tw) == [1, 2, 1]  # start at slot 1: 1, 2, 0, 1


def test_restore_ammo_plain_adds_to_the_start_slot(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(3), _ammo_weapon(3)])
    tw.weapons[0].ammo, tw.weapons[1].ammo = 3, 0
    _fire(sim, tw, {"Type": "RestoreAmmo", "Amount": 4})
    assert _ammo(tw) == [7, 0]  # no RoundRobin, no SlotIndex: weapons[start] += Amount, uncapped


def test_restore_ammo_zero_amount_does_nothing(fgd):
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [_ammo_weapon(3)])
    tw.weapons[0].ammo = 0
    _fire(sim, tw, {"Type": "RestoreAmmo", "SlotIndex": 0, "Amount": 0})
    assert _ammo(tw) == [0]


def test_change_subtask_enabled_toggles_root_tasks(fgd):
    from bloonsim.engine import weapons as W

    still = {"Type": "Projectile", "NumPersists": 1, "Movement": {"Type": "Forward", "Speed": 0.0}, "Tasks": []}
    w = {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "RequiresTargetToFire": False,
         "DisabledTasks": [1], "Tasks": [dict(still, Radius=1), dict(still, Radius=2)]}
    sim = F.Sim(fgd)
    tw = _tower(fgd, sim, [w])
    spec = T.spec(fgd, tw).weapons[0]

    def radii():
        out = sorted(float(t.private["radius"]) for t in list(sim.side.tasks.values()) + sim.side.pending_tasks
                     if t.kind == "projectile")
        for t in list(sim.side.tasks.values()) + sim.side.pending_tasks:
            t.alive = False
        sim.side.pending_tasks.clear()
        sim.side.tasks.clear()
        return out

    W.fire(sim.side, fgd, sim.ctx(), tw, tw.weapons[0], spec)
    assert radii() == [1.0]
    _fire(sim, tw, {"Type": "ChangeSubtaskEnabled", "ToEnable": [1], "ToDisable": [0]})
    W.fire(sim.side, fgd, sim.ctx(), tw, tw.weapons[0], spec)
    assert radii() == [2.0]
    _fire(sim, tw, {"Type": "ChangeSubtaskEnabled", "ToEnable": [0, 1]})
    W.fire(sim.side, fgd, sim.ctx(), tw, tw.weapons[0], spec)
    assert radii() == [1.0, 2.0]
