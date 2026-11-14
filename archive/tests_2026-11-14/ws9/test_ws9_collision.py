"""WS9: projectile collision rules read from the binary (ES §5.1a, §5.3, §5.4, §5.6a)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))

import ws3_fakes as F  # noqa: E402
from bloonsim.engine import projectiles as P  # noqa: E402
from bloonsim.engine import tasks  # noqa: E402
from bloonsim.engine.tasks import TaskContext  # noqa: E402
from bloonsim.unknowns import UnknownsConfig  # noqa: E402


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


@pytest.fixture
def fgd():
    return F.FakeGD()


def _run(sim, node, **kw):
    """Append ``node`` as a new root task of weapon X and run it (earlier projectiles keep their own task)."""
    from bloonsim.data.towers import WeaponSpec

    task = F.parse_task(node)
    old = sim.gd.weapons.get(("X", "x.weapon"))
    roots = (tuple(old.tasks) if old is not None else ()) + (task,)
    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={}, tasks=roots)
    base = dict(side=sim.side, gd=sim.gd, ctx=sim.ctx(), owner_player=0, origin=(100.0, 100.0),
                ref=("weapon", "X", "x.weapon"), path=(len(roots) - 1,))
    base.update(kw)
    tasks.run_task(task, TaskContext(**base))


def _projs(sim):
    return [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "projectile"]


def _still(**extra):
    node = {"Type": "Projectile", "NumPersists": 1, "Radius": 1, "Movement": {"Type": "Forward", "Speed": 0.0},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    node.update(extra)
    return node


def test_confirmed_knob_defaults():
    u = UnknownsConfig()
    assert u.aoe_center_on_hit == "projectile"
    assert u.seek_angle_is_full_cone is False
    assert u.collision_cell_reach == 1 and u.grid_scan_order == "x_major"
    assert u.force_persists_meaning == "ignore_popping_power"


def test_circle_to_line():
    px = np.array([50.0, 50.0, 50.0], dtype=np.float32)
    py = np.array([0.0, 30.0, 0.0], dtype=np.float32)
    r = np.array([5.0, 5.0, 5.0], dtype=np.float32)
    # sweep from (0, 0) along +x for 100: crosses circle 0, misses circle 1 (30 away)
    hit = P.circle_to_line(px, py, 0.0, 0.0, 100.0, 0.0, r)
    assert hit.tolist() == [True, False, True]
    # a sweep that stops short of the circle misses
    assert not P.circle_to_line(px[:1], py[:1], 0.0, 0.0, 40.0, 0.0, r[:1])[0]
    # a zero sweep never hits (the circle-circle test covers it)
    assert not P.circle_to_line(px[:1], py[:1], 50.0, 0.0, 0.0, 0.0, r[:1])[0]


def test_force_persists_keeps_num_persists_verbatim(fgd):
    sim = F.Sim(fgd)
    _run(sim, _still(NumPersists=0, ForcePersists=True))
    _run(sim, _still(NumPersists=0))
    a, b = _projs(sim)
    assert a.pierce_left == 0 and b.pierce_left == 1


def test_ring_marked_even_when_on_collision_returns_early(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, ms=sim.ms)
    sim.step()
    _run(sim, _still(CollisionType="Once", OnlyCollidePastCutOff=True))
    p = _projs(sim)[0]
    sim.step()
    b = sim.side.bloons
    row = b.id.tolist().index(bid)
    assert float(b.health[row]) == 10.0  # not landed: OnCollision returned
    assert p.id in b.hit_ring.get(bid, [])  # HandleCollision rang it anyway


def test_bounce_zeroes_pierce_but_not_infinite_pierce(fgd, monkeypatch):
    from bloonsim.engine import damage

    monkeypatch.setattr(damage, "task_can_damage_bloon", lambda *a, **k: False)
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, ms=sim.ms)
    sim.step()
    _run(sim, _still(NumPersists=3, TerminateOnZeroPersists=False))
    _run(sim, _still(NumPersists=-1))
    a, b = _projs(sim)
    sim.step()
    assert a.pierce_left == 0 and a.alive
    assert b.pierce_left == -1 and b.alive


def test_cell_range_grows_with_projectile_radius(fgd):
    from bloonsim.engine.targeting import collision_candidates

    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)  # cell x 7; the projectile's cell is 5
    sim.step()
    ctx = sim.ctx()
    assert collision_candidates(sim.side, fgd, ctx, 100.0, 100.0, 0.0).size == 0
    assert collision_candidates(sim.side, fgd, ctx, 100.0, 100.0, 30.0).size == 1


def test_round_end_rules(fgd):
    sim = F.Sim(fgd)
    _run(sim, _still(NumPersists=2, GrowsOnRoundEnd=True, AmountToGrow=5, MaxGrowth=4))
    _run(sim, _still(NumPersists=2, RemoveOnRoundEnd=True))
    _run(sim, _still(NumPersists=-1, GrowsOnRoundEnd=True, AmountToGrow=0, MaxGrowth=10,
                     TerminateOnZeroPersists=True))
    _run(sim, _still(NumPersists=2))
    sim.step()
    grow, remove, neg, plain = _projs(sim)
    tasks.on_round_end(sim.ms, fgd, sim.ctx())
    assert grow.alive and grow.pierce_left == 4  # 2 + 5 capped at 4
    assert not remove.alive
    # -1 + 0 = 0xFFFFFFFF > 10 unsigned -> capped at 10, so it survives with pierce 10
    assert neg.alive and neg.pierce_left == 10
    assert plain.alive and plain.pierce_left == 2


def test_round_end_terminates_non_positive_pierce_with_terminate_on_zero(fgd):
    sim = F.Sim(fgd)
    _run(sim, _still(NumPersists=-1, RemoveOnRoundEnd=False, GrowsOnRoundEnd=True, AmountToGrow=0,
                     MaxGrowth=-1, TerminateOnZeroPersists=True))
    _run(sim, _still(NumPersists=-1, GrowsOnRoundEnd=True, AmountToGrow=0, MaxGrowth=-1,
                     TerminateOnZeroPersists=False))
    sim.step()
    a, b = _projs(sim)
    tasks.on_round_end(sim.ms, fgd, sim.ctx())
    assert not a.alive and b.alive and b.pierce_left == -1


def test_goto_target_arrival_terminates(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 160.0, ms=sim.ms)
    sim.step()
    node = {"Type": "Projectile", "NumPersists": 5, "Radius": 1, "CollisionType": "None",
            "Movement": {"Type": "GoToTarget", "Speed": 600, "NextTargetRange": 0}}
    _run(sim, node, target_bloon=bid)
    p = _projs(sim)[0]
    assert p.private["mv"]["armed"]
    sim.step(6)  # 60 px at 10 px/tick: reaches the point (overshoot clamps onto it)
    assert p.alive and (p.x, p.y) == (100.0, 160.0)
    sim.step()  # d^2 <= 0.001 -> OnCutOffEnd, Terminate
    assert not p.alive and p.landed


def _hp(sim, bid):
    b = sim.side.bloons
    return float(b.health[b.id.tolist().index(bid)])


def test_damage_spread_pool_is_raw_amount_and_skips_popped_red(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, ms=sim.ms)
    sim.step()
    _run(sim, {"Type": "DamageSpread", "Amount": 5, "DamageType": "Plasma", "Range": 50}, hit_row=0)
    assert _hp(sim, a) == 0.0  # min(health 1, pool 5); the popped Red is skipped in pass 2


def test_damage_spread_popped_layer_gets_child_health_and_mld_kill(fgd):
    import dataclasses

    from bloonsim.constants import STATUS_FLAGS

    fgd.bloons["Ceramic"] = dataclasses.replace(fgd.bloons["Ceramic"], children=("Red",))
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, ms=sim.ms)
    sim.step()
    _run(sim, {"Type": "DamageSpread", "Amount": 13, "DamageType": "Plasma", "Range": 50}, hit_row=0)
    # pass 1: 10 (its health); then min(Red InitialHealth 1, pool) per pass until the pool is 0
    assert _hp(sim, a) == -3.0
    assert sim.side.bloons.statuses[a][STATUS_FLAGS["MultiLayerDamage"]].params["flag_0x74"] is True


def test_random_point_formula():
    import math

    from bloonsim.engine.tasks import core

    f = np.float32
    rf = {"lehmer": 1, "full_range": False}
    x, y = core._random_point(rf, f(105.0), {"MinimumRange": 0})
    ang = f(f(359.0) * f(f(16807) * f(4.656612873077393e-10)))  # Lehmer 1 -> 16807 -> 282475249
    r = f(282475249 % 105)
    rad = f(f(ang * f(math.pi)) / f(180.0))
    assert (x, y) == (f(f(math.cos(float(rad))) * r), f(f(math.sin(float(rad))) * r))
    rf2 = {"lehmer": 1, "full_range": True}
    x2, y2 = core._random_point(rf2, f(105.0), {"MinimumRange": 0})
    assert abs(math.hypot(float(x2), float(y2)) - 105.0) < 1e-3 and rf2["lehmer"] == 16807


def _tower(sim, fgd, x, y):
    from bloonsim.engine import towers as T

    F.simple_tower(fgd, "G", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    return T.create_tower(sim.side, fgd, sim.ctx(), "G", x, y, owner=0, price_paid=0.0)


_SPIKE = {"Type": "Projectile", "NumPersists": 1, "Radius": 1, "Movement": {"Type": "Forward", "Speed": 0.0}}


def test_random_fire_path_only_snaps_to_the_track(fgd):
    sim = F.Sim(fgd)
    tw = _tower(sim, fgd, 120.0, 110.0)
    node = {"Type": "RandomFire", "Range": 60, "OnlyTargetPathLocations": True, "FireFullRange": True,
            "TargetIsWeaponTaskOrigin": True, "Tasks": [_SPIKE]}
    _run(sim, node, tower=tw, origin=(120.0, 110.0))
    ps = _projs(sim)
    assert len(ps) == 1 and ps[0].y == 100.0  # the nearest track point (y = 100) within 15


def test_random_fire_wait_fires_one_tick_after_expiry_from_the_tower(fgd):
    sim = F.Sim(fgd)
    tw = _tower(sim, fgd, 120.0, 110.0)
    node = {"Type": "RandomFire", "Range": 60, "WaitTimeRange": [0.05, 0.05], "TargetIsWeaponTaskOrigin": True,
            "Tasks": [_SPIKE]}
    _run(sim, node, tower=tw, origin=(0.0, 0.0))
    live = [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "randomfire"]
    assert len(live) == 1
    st = live[0]
    n = 0
    while st.alive and n < 10:
        sim.step()
        n += 1
    assert not st.alive and st.origin == (120.0, 110.0) and len(_projs(sim)) == 1


def test_goto_target_without_bloon_heads_for_origin_and_is_unarmed(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "Projectile", "NumPersists": 5, "Radius": 1,
            "Movement": {"Type": "GoToTarget", "Speed": 600, "NextTargetRange": 180}}
    _run(sim, node, target_point=(300.0, 300.0))
    p = _projs(sim)[0]
    # [verify2] the constructor's (0, 0) is the world origin: side-local -FIELD_ORIGIN
    from bloonsim.engine.targeting import field_origin

    ox, oy = field_origin(sim.side)
    assert p.private["mv"]["point"] == (-ox, -oy) and not p.private["mv"]["armed"]
