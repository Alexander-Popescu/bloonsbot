"""WS3 projectiles (ES §5.1-5.4): timing, collide-then-move, sweep, hit memory, pierce, immunities."""

from __future__ import annotations

import math

import numpy as np

import ws3_fakes as F
from bloonsim.engine import damage as D
from bloonsim.engine import projectiles as P
from bloonsim.engine import towers as T
from bloonsim.engine.tasks import TaskContext
from bloonsim.match.events import EventKind


def proj_task(pierce=1, dmg_type="Piercing", amount=1, speed=0.0, cutoff=None, coll="Once", radius=2.0, **extra):
    mv = {"Type": "Forward", "Speed": speed}
    if cutoff is not None:
        mv["CutOffDistance"] = cutoff
    node = {"Type": "Projectile", "NumPersists": pierce, "CollisionType": coll, "Radius": radius, "Movement": mv,
            "Tasks": [{"Type": "Damage", "DamageType": dmg_type, "Amount": amount}]}
    node.update(extra)
    return F.parse_task(node)


def spawn(sim: F.Sim, task, x=50.0, y=50.0, heading=math.pi / 2, camo=False):
    ctx = sim.ctx()
    tctx = TaskContext(side=sim.side, gd=sim.gd, ctx=ctx, owner_player=0, origin=(x, y),
                       ref=("weapon", "X", "x.weapon"), path=(0,), heading=heading, can_hit_camo=camo)
    return P.spawn_projectile(sim.side, sim.gd, ctx, task, tctx=tctx)


def install(sim: F.Sim, task) -> None:
    """Make ("weapon","X","x.weapon") resolve to a weapon whose root task 0 is ``task``."""
    from bloonsim.data.towers import WeaponSpec

    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={}, tasks=(task,))


def health(sim: F.Sim, bid: int) -> float:
    b = sim.side.bloons
    return float(b.health[b.id.tolist().index(bid)])


def popped(sim: F.Sim, bid: int) -> bool:
    b = sim.side.bloons
    return bool(b.popped[b.id.tolist().index(bid)])


def test_dart_fired_in_N_collides_in_N1_at_spawn_and_pops_in_N2(fgd):
    dart = {"TargetRange": 100.0, "CooldownTime": 0.75, "FireDelayTime": 0.2,
            "Tasks": [{"Type": "Projectile", "NumPersists": 1, "CollisionType": "Once", "Radius": 1,
                       "Movement": {"Type": "Forward", "Speed": 805.0, "CutOffDistance": 161},
                       "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}]}
    F.simple_tower(fgd, "DartMonkey", dart)
    sim = F.Sim(fgd)
    T.create_tower(sim.side, fgd, sim.ctx(), "DartMonkey", 100.0, 100.0, owner=0, price_paid=200.0)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, ms=sim.ms)  # sits on the spawn point
    fired_tick = None
    for _ in range(20):
        sim.step()
        if sim.projectiles():
            fired_tick = sim.ms.tick
            break
    assert fired_tick is not None
    assert not popped(sim, bid)  # fired in TOWERS of tick N: no collision yet
    sim.step()  # N+1: zero-length sweep at the spawn point
    assert popped(sim, bid) and sim.side.bloons.alive[0]
    sim.step()  # N+2: the pop resolves
    assert sim.popped_at[bid] == fired_tick + 2


def test_collide_then_move_and_last_move_untested(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5, speed=600.0, cutoff=10.0)  # 10 u/tick, dies after the first move
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Red", 66.0, 50.0, ms=sim.ms)  # out of reach at spawn, overlapped after the move
    p = spawn(sim, t)
    sim.step()
    assert not p.alive  # moved past the bloon and died at cutoff: that move was never tested
    assert not popped(sim, bid)


def test_swept_segment_hits_bloon_between_positions(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5, speed=1800.0, radius=0.0)  # 30 u/tick
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Red", 65.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step()  # collide at spawn (miss), move to x=80
    assert not popped(sim, bid)
    sim.step()  # segment 50->80 crosses the bloon at 65
    assert popped(sim, bid)
    assert p.pierce_left == 4


def test_explosive_on_black_spends_pierce_without_damage(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=3, dmg_type="Explosive")
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Black", 50.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step()
    assert p.pierce_left == 2 and p.alive
    assert health(sim, bid) == 1.0 and not popped(sim, bid)


def test_piercing_on_lead_sets_pierce_zero(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5, dmg_type="Piercing")
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Lead", 50.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step()
    assert p.pierce_left == 0 and not p.alive
    assert health(sim, bid) == 1.0


def test_plasma_on_lead_no_bounce(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5, dmg_type="Plasma")
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Lead", 50.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step()
    assert p.pierce_left == 4 and popped(sim, bid)


def test_frozen_bloon_bounces_piercing(fgd):
    from bloonsim.constants import STATUS_FLAGS

    sim = F.Sim(fgd)
    t = proj_task(pierce=5, dmg_type="Piercing")
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Red", 50.0, 50.0, ms=sim.ms)
    sim.side.bloons.statuses[bid] = {STATUS_FLAGS["Ice"]: object()}
    p = spawn(sim, t)
    sim.step()
    assert p.pierce_left == 0 and health(sim, bid) == 1.0


def test_spike_o_pult_damages_at_most_50_distinct(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=50, speed=385.0, cutoff=440.0, radius=5.0)
    install(sim, t)
    ids = [F.add_bloon(sim.side, fgd, "Red", 52.0 + 3.0 * i, 50.0, ms=sim.ms) for i in range(60)]
    p = spawn(sim, t)
    sim.step(40)
    hit = [b for b in ids if popped(sim, b) or not sim.side.bloons.alive[sim.side.bloons.id.tolist().index(b)]]
    assert len(hit) == 50
    assert not p.alive


def test_once_never_hits_same_bloon_twice(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=10, speed=0.0)
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 50.0, 50.0, health=100.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step(10)
    assert health(sim, bid) == 99.0 and p.pierce_left == 9


def test_once_never_hits_descendants(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=10, speed=0.0)
    install(sim, t)
    parent = F.add_bloon(sim.side, fgd, "Blue", 50.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step()
    assert popped(sim, parent)
    # WS2 creates the child with a copy of the parent's projectile ring (ES §3.3)
    child = F.add_bloon(sim.side, fgd, "Red", 50.0, 50.0, ms=sim.ms)
    sim.side.bloons.hit_ring[child] = list(sim.side.bloons.hit_ring[parent])
    sim.step(5)
    assert not popped(sim, child) and p.pierce_left == 9


def test_once_moab_hit_list_and_ancestors(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=10, speed=0.0)
    install(sim, t)
    moab = F.add_bloon(sim.side, fgd, "MOAB", 50.0, 50.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step(3)
    assert p.hit_moabs == [moab] and health(sim, moab) == 199.0
    cer = F.add_bloon(sim.side, fgd, "Ceramic", 50.0, 50.0, ms=sim.ms)
    sim.side.bloons.moab_ancestors[cer] = [moab]
    sim.step(3)
    assert health(sim, cer) == 10.0


def test_continual_hits_every_tick(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=20, speed=0.0, coll="Continual", dmg_type="Plasma")
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 50.0, 50.0, health=100.0, ms=sim.ms)
    p = spawn(sim, t)
    sim.step(5)
    assert health(sim, bid) == 95.0 and p.pierce_left == 15


def test_camo_needs_can_hit_camo(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5)
    install(sim, t)
    bid = F.add_bloon(sim.side, fgd, "Red", 50.0, 50.0, camo=True, ms=sim.ms)
    p = spawn(sim, t, camo=False)
    sim.step(2)
    assert not popped(sim, bid)
    p2 = spawn(sim, t, camo=True)
    sim.step()
    assert popped(sim, bid) and p.pierce_left == 5 and p2.pierce_left == 4


def test_terminate_tasks_run_once_on_zero_pierce(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "Projectile", "NumPersists": 1, "CollisionType": "Once", "Radius": 2,
            "Movement": {"Type": "Forward", "Speed": 0.0}, "TasksToProcessOnCollision": [0],
            "TasksToProcessOnTerminate": [1],
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1},
                      {"Type": "AreaOfEffect", "Range": 30, "MaxTargets": -1,
                       "Tasks": [{"Type": "Damage", "DamageType": "Explosive", "Amount": 1}]}]}
    t = F.parse_task(node)
    install(sim, t)
    a = F.add_bloon(sim.side, fgd, "Ceramic", 50.0, 50.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Ceramic", 70.0, 50.0, ms=sim.ms)
    spawn(sim, t)
    sim.step(3)
    assert health(sim, a) == 8.0  # 1 piercing + 1 explosive
    assert health(sim, b) == 9.0  # only the explosion


def test_disabled_terminate_tasks_do_not_run(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "Projectile", "NumPersists": 1, "CollisionType": "Once", "Radius": 2,
            "Movement": {"Type": "Forward", "Speed": 0.0}, "DisabledTasks": [1],
            "TasksToProcessOnCollision": [0], "TasksToProcessOnTerminate": [1],
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1},
                      {"Type": "AreaOfEffect", "Range": 30, "MaxTargets": -1,
                       "Tasks": [{"Type": "Damage", "DamageType": "Explosive", "Amount": 1}]}]}
    t = F.parse_task(node)
    install(sim, t)
    b = F.add_bloon(sim.side, fgd, "Ceramic", 70.0, 50.0, ms=sim.ms)
    F.add_bloon(sim.side, fgd, "Ceramic", 50.0, 50.0, ms=sim.ms)
    spawn(sim, t)
    sim.step(3)
    assert health(sim, b) == 10.0


def test_lifetime_strictly_greater(fgd):
    sim = F.Sim(fgd)
    t = proj_task(pierce=5, speed=0.0, HasLimitedDuration=True, LimitedDuration=0.1)
    install(sim, t)
    p = spawn(sim, t)
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    acc, n = 0.0, 0
    while not acc > f32(0.1):
        acc, n = f32(acc + DT), n + 1
    sim.step(n - 1)
    assert p.alive
    sim.step()
    assert not p.alive


def test_spread_draws_tower_rng(fgd):
    from bloonsim.rng import minstd_next

    F.simple_tower(fgd, "T", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "T", 50.0, 50.0, owner=0, price_paid=0.0)
    tw.rng_state = 1
    t = proj_task(pierce=1, SpreadAngle=30, HasRandomOrientation=True)
    install(sim, t)
    ctx = sim.ctx()
    tctx = TaskContext(side=sim.side, gd=fgd, ctx=ctx, owner_player=0, tower=tw, origin=(50.0, 50.0),
                       ref=("weapon", "X", "x.weapon"), path=(0,), heading=0.0)
    p = P.spawn_projectile(sim.side, fgd, ctx, t, tctx=tctx)
    r1 = minstd_next(1)
    assert tw.rng_state == minstd_next(r1)  # spread draw + cosmetic orientation draw
    expected = math.radians(np.float32(np.float32(np.float32(r1 * 30.0) / 2.0**31) - np.float32(15.0)))
    assert abs(p.heading - float(expected)) < 1e-6


def test_apply_damage_immunity_and_typeless(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Lead", 50.0, 50.0, ms=sim.ms)
    ctx = sim.ctx()
    r = D.apply_damage(sim.side, fgd, ctx, 0, 1, "Piercing")
    assert not r.damaged and r.bounce
    r = D.apply_damage(sim.side, fgd, ctx, 0, 1, "Piercing", can_pop_all=True)
    assert r.damaged and r.marked_popped
    bid2 = F.add_bloon(sim.side, fgd, "Black", 60.0, 50.0, ms=sim.ms)
    r = D.apply_damage(sim.side, fgd, ctx, 1, 1, "")
    assert r.damaged and popped(sim, bid2)
    assert bid


def test_unknown_radius_reports_once(fgd):
    """[WS9] The Radius default is CONFIRMED (ES §5.3a): no GraphicName -> 5.0, no UNKNOWN report; an unknown
    GraphicName frame still reports once."""
    sim = F.Sim(fgd)
    node = {"Type": "Projectile", "NumPersists": 1, "Movement": {"Type": "Forward", "Speed": 0.0},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    t = F.parse_task(node)
    install(sim, t)
    p = spawn(sim, t)
    assert p.private["radius"] == 5.0
    node2 = dict(node, GraphicName="no_such_frame")
    t2 = F.parse_task(node2)
    install(sim, t2)
    spawn(sim, t2)
    spawn(sim, t2)
    knobs = [e.data["knob"] for e in sim.ms.events.events if e.kind is EventKind.UNKNOWN_FALLBACK]
    assert knobs == ["projectile_default_radius"]
