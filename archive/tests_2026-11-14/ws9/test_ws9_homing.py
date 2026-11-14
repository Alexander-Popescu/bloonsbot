"""WS9: CTargetMovement from the binary (ES §5.6f).

OnWeaponFired @0x1004117c2, Process @0x10041195c, HandleEvent(popped @0x100411656 / upgraded @0x100411686 /
escaped @0x1004116b6 -> OnTargetLost @0x100411792), OnCollision @0x100411776."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))

import ws3_fakes as F  # noqa: E402
from bloonsim.engine import projectiles as P  # noqa: E402
from bloonsim.engine import tasks  # noqa: E402
from bloonsim.engine.tasks import TaskContext  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


@pytest.fixture
def fgd():
    return F.FakeGD()


def _fire(sim, mv, **kw):  # noqa: ANN001, ANN003
    from bloonsim.data.towers import WeaponSpec

    node = {"Type": "Projectile", "NumPersists": 1, "Radius": 2, "CollisionType": "Once",
            "Movement": {"Type": "Target", **mv}, "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    task = F.parse_task(node)
    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={}, tasks=(task,))
    base = dict(side=sim.side, gd=sim.gd, ctx=sim.ctx(), owner_player=0, origin=(100.0, 100.0),
                ref=("weapon", "X", "x.weapon"), path=(0,))
    base.update(kw)
    tasks.run_task(task, TaskContext(**base))
    return [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "projectile"][-1]


def test_fired_at_target_registered_and_popped_moves_to_first_child(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 40.0, ms=sim.ms)
    sim.step()
    p = _fire(sim, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 10, "SeekAngle": 30}, target_bloon=bid, heading=0.0)
    assert p.private["mv"]["target"] == bid and sim.side.homing[bid] == [p.id]
    P.homing_event(sim.side, fgd, sim.ctx(), "popped", bid, 777)
    assert p.private["mv"]["target"] == 777 and sim.side.homing == {777: [p.id]}
    P.homing_event(sim.side, fgd, sim.ctx(), "upgraded", 777, 778)
    assert p.private["mv"]["target"] == 778
    P.homing_event(sim.side, fgd, sim.ctx(), "popped", 778, None)  # no children: null target
    assert p.private["mv"]["target"] is None and p.alive


def test_outside_seek_angle_not_taken_at_fire(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 160.0, 100.0, ms=sim.ms)  # 90 degrees off an upward shot
    sim.step()
    p = _fire(sim, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 10, "SeekAngle": 45}, target_bloon=bid, heading=0.0)
    assert p.private["mv"]["target"] is None


def test_escape_terminates_with_terminate_on_no_target(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 40.0, ms=sim.ms)
    sim.step()
    p = _fire(sim, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 10, "SeekAngle": 30, "TerminateOnNoTarget": True},
              target_bloon=bid, heading=0.0)
    P.homing_event(sim.side, fgd, sim.ctx(), "escaped", bid)
    assert not p.alive


def test_found_target_is_not_stored_and_turn_is_limited(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 200.0, 100.0, ms=sim.ms)  # to the right of an upward shot
    sim.step()
    p = _fire(sim, {"Speed": 60, "TurnSpeed": 90, "TargetRange": 900, "SeekAngle": 360, "TargetMode": "First"},
              heading=0.0)
    x0, y0 = p.x, p.y
    task = P.task_of(fgd, sim.ctx(), p)
    P._move_target(sim.side, fgd, sim.ctx(), p, task, task.params["Movement"])
    m = p.private["mv"]
    assert m["target"] is None  # FindTarget result used, not stored (0x1004119c7)
    # one tick turns by DegToRad(90 * dt) = 1.5 degrees from straight up toward the bloon (clockwise on screen)
    dx, dy = m["dir"]
    turned = math.degrees(math.atan2(dx, -dy))
    assert abs(turned - 1.5) < 1e-3
    s = f32(f32(60.0) * sim.ctx().dt)
    assert p.x == f32(x0 + f32(s * dx)) and p.y == f32(y0 + f32(s * dy))
    assert m["travelled"] == s


def test_seek_first_last_use_distance_travelled_not_distance_to_end(fgd, monkeypatch):
    """[fix-seek] FindTarget @0x100411d0c compares the bloon's raw +0x340 (distance travelled): First = max
    (0x100411f46), Last = min (0x100412029). Routes of different length (as on mine: 1581 / 1497 px) make it
    disagree with the tower rule (least distance to the end): A travelled more but has more left to go."""
    from bloonsim.engine import paths

    long_, short = F.fake_routes(1581.0)[0], F.fake_routes(1497.0)[0]
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: {0: long_, 1: short})
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 130.0, 100.0, distance=164.0, route=0, ms=sim.ms)  # 1417 to go
    b = F.add_bloon(sim.side, fgd, "Red", 70.0, 100.0, distance=125.0, route=1, ms=sim.ms)  # 1372 to go
    sim.step()
    ctx = sim.ctx()
    from bloonsim.engine.targeting import dist_to_end, find_target, rows_in_range

    rows = rows_in_range(sim.side, fgd, ctx, 100.0, 100.0, 900.0, camo_ok=False)
    d2e = dict(zip(sim.side.bloons.id[rows].tolist(), dist_to_end(sim.side, fgd, ctx, rows).tolist()))
    assert d2e[b] < d2e[a]  # the tower rule picks b for First, a for Last
    assert find_target(sim.side, fgd, ctx, rows, "First", (100.0, 100.0)) == b
    assert find_target(sim.side, fgd, ctx, rows, "Last", (100.0, 100.0)) == a

    def seek(s, mode):  # noqa: ANN001, ANN202
        p = _fire(s, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 900, "SeekAngle": 360, "TargetMode": mode},
                  heading=0.0)
        return P._seek(s.side, fgd, s.ctx(), p, P.task_of(fgd, s.ctx(), p).params["Movement"])

    assert seek(sim, "First") == a
    assert seek(sim, "Last") == b
    # First's best starts at -1.0 (@0x100b0da80, taken when d >= best): a bloon at -2 is never First; Last has no bound
    sim2 = F.Sim(fgd)
    c = F.add_bloon(sim2.side, fgd, "Red", 130.0, 100.0, distance=-2.0, route=0, ms=sim2.ms)
    sim2.step()
    assert seek(sim2, "First") is None
    assert seek(sim2, "Last") == c


def test_collision_resets_travelled_only_with_cutoff_from_spotter(fgd):
    sim = F.Sim(fgd)
    p = _fire(sim, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 10, "SeekAngle": 30,
                    "ActivateCutOffFromSpotter": True}, heading=0.0)
    p.private["mv"]["travelled"] = 5.0
    P._target_on_collision(p)
    assert p.private["mv"]["travelled"] == 0.0
    q = _fire(sim, {"Speed": 0, "TurnSpeed": 0, "TargetRange": 10, "SeekAngle": 30}, heading=0.0)
    q.private["mv"]["travelled"] = 5.0
    P._target_on_collision(q)
    assert q.private["mv"]["travelled"] == 5.0
