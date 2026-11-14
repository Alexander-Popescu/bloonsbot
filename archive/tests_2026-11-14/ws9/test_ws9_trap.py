"""WS9: Bloon Trap — CRBELimitedProjectile (OnCollision @0x10038deb2, Terminate @0x10038e23c) and CTrapBloonTask
(FireAt @0x10037e742) from the binary (ES §5.6g)."""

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


def _trap(max_rbe, **extra):  # noqa: ANN001, ANN003
    return {"Type": "RBEProjectile", "MaxRBE": max_rbe, "NumPersists": -1, "Radius": 5, "CollisionType": "Once",
            "TasksToProcessOnCollision": [0], "TasksToProcessOnTerminate": [1],
            "Movement": {"Type": "Forward", "Speed": 0.0},
            "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1, "InformDamageFromParentTask": True},
                      {"Type": "Collectable", "MoneyRange": [0, 0], "Duration": 15, "CollectionRadius": 50}],
            **extra}


def _fire(sim, node, tower=None):  # noqa: ANN001
    from bloonsim.data.towers import WeaponSpec

    task = F.parse_task(node)
    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={}, tasks=(task,))
    tasks.run_task(task, TaskContext(side=sim.side, gd=sim.gd, ctx=sim.ctx(), owner_player=0, tower=tower,
                                     origin=(100.0, 100.0), ref=("weapon", "X", "x.weapon"), path=(0,)))
    return [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "projectile"][-1]


def _collectables(sim):  # noqa: ANN001
    return [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "collectable"]


def test_capture_overshoots_max_and_pays_captured_rbe(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, ms=sim.ms)
    p = _fire(sim, _trap(50))
    sim.step()
    assert not p.alive and p.private["rbe_cur"] == 104  # the whole Ceramic counts, no clamp (0x10038e0cf)
    b = sim.side.bloons
    row = b.id.tolist().index(bid)
    assert float(b.health[row]) == 10.0 - 50.0  # InformDamageFromParentTask: Amount = min(104, 50 - 0)
    (c,) = _collectables(sim)
    assert c.value == 104.0  # Terminate sets the collectable's MoneyRange to (cur, cur)


def test_capture_counts_until_full(fgd):
    sim = F.Sim(fgd)
    for _ in range(3):
        F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, ms=sim.ms)
    p = _fire(sim, _trap(5))
    sim.step()
    assert p.alive and p.private["rbe_cur"] == 3


def test_min_required_path_traversal(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, distance=500.0, ms=sim.ms)  # 0.5 of the 1000 route
    p = _fire(sim, _trap(5, MinRequiredPathTraversal=0.8))
    sim.step()
    assert p.private["rbe_cur"] == 0


def test_trap_bloon_kills_without_children_and_counts_rbe(fgd):
    F.simple_tower(fgd, "Eng", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "Eng", 50.0, 50.0, owner=0, price_paid=0.0)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, ms=sim.ms)
    row = sim.side.bloons.id.tolist().index(bid)
    tasks.run_task(F.parse_task({"Type": "TrapBloon", "RemovesBloon": True}),
                   TaskContext(side=sim.side, gd=fgd, ctx=sim.ctx(), owner_player=0, tower=tw, hit_row=row))
    b = sim.side.bloons
    assert bool(b.popped[row]) and float(b.health[row]) == 10.0 - 104 * 2000.0
    assert sim.side.stats["pops_by_tower"][tw.id] == 104
    assert sim.side.bloons.engine_flags.get(bid, 0) & 0x1  # locked (+0x2f8)
