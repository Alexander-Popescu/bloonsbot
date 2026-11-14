"""WS3 task handlers and movement types (MultiFire, AoE, TimerFire, ChainTasks, curves, homing, ...)."""

from __future__ import annotations

import math

import pytest

import ws3_fakes as F
from bloonsim.engine import tasks
from bloonsim.engine.tasks import TaskContext


def install(sim, *root_tasks):
    from bloonsim.data.towers import WeaponSpec

    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={}, tasks=tuple(root_tasks))


def tctx(sim, i=0, **kw):
    base = dict(side=sim.side, gd=sim.gd, ctx=sim.ctx(), owner_player=0, origin=(100.0, 100.0),
                ref=("weapon", "X", "x.weapon"), path=(i,))
    base.update(kw)
    return TaskContext(**base)


def run(sim, task, **kw):
    install(sim, task)
    tasks.run_task(task, tctx(sim, **kw))


def hp(sim, bid):
    b = sim.side.bloons
    return float(b.health[b.id.tolist().index(bid)])


def projs(sim):
    return [t for t in list(sim.side.tasks.values()) + sim.side.pending_tasks if t.kind == "projectile"]


STILL = {"Type": "Projectile", "NumPersists": 1, "Radius": 1, "Movement": {"Type": "Forward", "Speed": 0.0},
         "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}


def test_tack_multifire_radial_with_offsets(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "MultiFire", "InitialOffset": 0.0, "AngleIncrement": 45.0, "FireCount": 8, "AimAtTarget": False,
            "Offsets": [[0, -21], [14.85, -14.85], [21, 0], [14.85, 14.85], [0, 21], [-14.85, 14.85], [-21, 0],
                        [-14.85, -14.85]], "Tasks": [STILL]}
    run(sim, F.parse_task(node), heading=1.0)
    ps = projs(sim)
    assert len(ps) == 8 and len({p.id for p in ps}) == 8
    for i, p in enumerate(ps):
        # [VERIFY] unaimed shot 0 points at game angle 0 = screen right (CMultiFireTask::FireShots), sim heading 90
        assert abs(p.heading - math.radians(90 + 45 * i)) < 1e-9
        dx, dy = math.sin(p.heading), -math.cos(p.heading)  # each offset points along its own shot
        assert abs((p.x - 100.0) - 21 * dx) < 0.01 and abs((p.y - 100.0) - 21 * dy) < 0.01


def test_aimed_multifire_offsets_around_aim(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "MultiFire", "InitialOffset": -15.0, "AngleIncrement": 30.0, "FireCount": 2, "Tasks": [STILL]}
    run(sim, F.parse_task(node), heading=math.pi / 2)
    hs = sorted(math.degrees(p.heading) for p in projs(sim))
    assert hs == pytest.approx([75.0, 105.0])


def test_multifire_shot_delay_uses_timers(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "MultiFire", "FireCount": 3, "AngleIncrement": 0, "ShotDelay": 0.1, "Tasks": [STILL]}
    run(sim, F.parse_task(node), heading=0.0)
    assert len(projs(sim)) == 1
    sim.step(6)
    assert len(projs(sim)) == 2
    sim.step(6)
    assert len(projs(sim)) == 3


def test_aoe_inclusive_hitaddon_maxtargets_camo_lead(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 160.0, 100.0, ms=sim.ms)  # exactly at range 60
    b = F.add_bloon(sim.side, fgd, "Red", 161.0, 100.0, ms=sim.ms)  # just outside
    m = F.add_bloon(sim.side, fgd, "MOAB", 100.0, 200.0, ms=sim.ms)  # 100 <= 60 + 45
    c = F.add_bloon(sim.side, fgd, "Red", 100.0, 110.0, camo=True, ms=sim.ms)
    lead = F.add_bloon(sim.side, fgd, "Lead", 110.0, 100.0, ms=sim.ms)
    sim.step()
    aoe = {"Type": "AreaOfEffect", "Range": 60, "MaxTargets": -1, "CanHitLead": False,
           "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}
    run(sim, F.parse_task(aoe))
    assert hp(sim, a) == 0 and hp(sim, b) == 1 and hp(sim, m) == 199 and hp(sim, c) == 1 and hp(sim, lead) == 1
    run(sim, F.parse_task({**aoe, "CanHitLead": True}), can_hit_camo=True)
    assert hp(sim, c) == 0 and hp(sim, lead) == 0


def test_aoe_max_targets_scan_order(fgd):
    sim = F.Sim(fgd)
    ids = [F.add_bloon(sim.side, fgd, "Ceramic", 100.0 + i, 100.0, distance=10.0 * i, ms=sim.ms) for i in range(5)]
    sim.step()
    aoe = {"Type": "AreaOfEffect", "Range": 60, "MaxTargets": 2,
           "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}
    run(sim, F.parse_task(aoe))
    assert [hp(sim, i) for i in ids] == [10, 10, 10, 9, 9]  # same cell: least dist to end first


def test_aoe_with_duration_refires_each_tick(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, health=100.0, ms=sim.ms)
    sim.step()
    aoe = {"Type": "AreaOfEffect", "Range": 30, "MaxTargets": -1, "Duration": 0.1,
           "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}
    run(sim, F.parse_task(aoe))
    assert hp(sim, bid) == 99
    sim.step(10)
    assert hp(sim, bid) == 94  # fired at creation + 5 more ticks while elapsed < 0.1


def test_timer_fire(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "TimerFire", "TimeDelay": 0.1, "Tasks": [STILL]}
    run(sim, F.parse_task(node))
    # [tv-bomb] CTimerFireTask::Process counts 0.1 down by f32 dt: still > 0 after 6 ticks, fires on the 7th
    # (real trace: MOAB Assassin AoE 7 ticks after the hit)
    sim.step(6)
    assert projs(sim) == []
    sim.step(1)
    assert len(projs(sim)) == 1


def test_timer_fire_loops(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "TimerFire", "TimeDelay": 0.05, "Loops": True, "NumLoops": 3, "Tasks": [STILL]}
    run(sim, F.parse_task(node))
    sim.step(30)
    # TimerFire counts down (CTimerFireTask::Process 0x100497b48): fires once, then once per NumLoops -> 1 + 3
    assert len(projs(sim)) == 4


def test_chain_tasks_binary(fgd):
    # [WS9] CChainWeaponTask (ES §5.6c): the root is struck at once; each node attacks after 3 ticks (> 0.05 s);
    # Path fires before it checks jumps < 0, so a node with jumps 0 still strikes its next bloon.
    from bloonsim.engine import towers as T

    F.simple_tower(fgd, "G", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "G", 50.0, 300.0, owner=0, price_paid=0.0)
    ids = [F.add_bloon(sim.side, fgd, "Red", 100.0 + 50.0 * i, 100.0, ms=sim.ms) for i in range(6)]
    far = F.add_bloon(sim.side, fgd, "Red", 100.0, 400.0, ms=sim.ms)
    sim.step()
    node = {"Type": "ChainTasks", "NumPersists": 4, "NumJumps": 3, "CutOffDistance": 60,
            "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}
    run(sim, F.parse_task(node), hit_row=0, tower=tw)
    assert [hp(sim, i) for i in ids] == [0, 1, 1, 1, 1, 1]
    sim.step(30)
    assert [hp(sim, i) for i in ids] == [0, 0, 0, 0, 0, 1] and hp(sim, far) == 1
    chain = [t for t in sim.side.tasks.values() if t.kind == "chain"]
    assert chain and chain[0].alive and chain[0].state == 1  # lingering 0.65 s
    sim.step(40)
    assert not chain[0].alive


@pytest.mark.parametrize("weapon_params, underground, expect", [
    ({}, False, [0, 0, 0, 0, 0, 1]),
    ({}, True, [0, 0, 1, 1, 1, 1]),  # the underground bloon (index 2) breaks the chain: nothing else within 60 of #1
    ({"CanTargetUnderground": True}, True, [0, 0, 0, 0, 0, 1]),
    ({"TargetingFilter": {"Exclude": {"BloonType": ["Blue"]}}}, False, [0, 0, 1, 1, 1, 1]),
])
def test_chain_attack_uses_weapon_filter(fgd, weapon_params, underground, expect):
    # [fix-chain] CChainWeaponTask::Attack @0x1003a0dcc copies the CWeapon filter (weapon+0x1a8: TargetingFilter +
    # exclude IsUnderground unless CanTargetUnderground, CWeaponFactory::Create @0x1000ae1d1) for GetBloonsInRange.
    # Real trace: battles_tv mine tick 3385, the Apprentice's Lightning Bolt chain skips bloons in the tunnel.
    from bloonsim.data.towers import WeaponSpec
    from bloonsim.engine import towers as T

    F.simple_tower(fgd, "G", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "G", 50.0, 300.0, owner=0, price_paid=0.0)
    ids = [F.add_bloon(sim.side, fgd, "Blue" if i == 2 else "Red", 100.0 + 50.0 * i, 100.0, ms=sim.ms)
           for i in range(6)]
    sim.side.bloons.underground[2] = underground
    sim.step()
    node = F.parse_task({"Type": "ChainTasks", "NumPersists": 4, "NumJumps": 3, "CutOffDistance": 60,
                         "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]})
    install(sim, node)
    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params=dict(weapon_params),
                                                   tasks=(node,))
    tasks.run_task(node, tctx(sim, hit_row=0, tower=tw))
    sim.step(30)
    assert [hp(sim, i) for i in ids] == expect


def test_boomerang_curve_returns_and_new_id_per_loop(fgd):
    sim = F.Sim(fgd)
    curves = [[[0, 0], [0, 0], [71.68, 35.2], [83.84, -17.28]],
              [[83.84, -17.28], [96.64, -69.76], [28.8, -101.76], [-8.32, -7.04]]]
    node = {"Type": "Projectile", "NumPersists": 3, "Radius": 1, "CollisionType": "Once",
            "Movement": {"Type": "MotionCurve", "Curves": curves, "Speed": 360, "AngleOffset": 0.0,
                         "TerminateAtEndOfCurve": True},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    run(sim, F.parse_task(node), heading=0.0)
    p = projs(sim)[0]
    xs = []
    for _ in range(200):
        sim.step()
        if not p.alive:
            break
        xs.append((p.x, p.y))
    assert not p.alive
    far = max(math.hypot(x - 100.0, y - 100.0) for x, y in xs)
    assert far > 70.0
    # [VERIFY] the last drawn sample lies before the curve end (t < 1 of the 300-sample cache; the game's
    # CMotionCurveMovement::Process skips the move on the tick t reaches 1): ~18 u from the hand, not 10.9
    assert math.hypot(xs[-1][0] - 100.0, xs[-1][1] - 100.0) < 20.0
    # the curve's local +x is the launch heading (0 = up): the far point lies above the tower
    ux, uy = min(xs, key=lambda q: q[1])
    assert uy < 100.0 - 70.0
    # [VERIFY] CalculateMotionCurveLoops(1) = 1 and no data modifier changes it: a curve never loops. Without
    # TerminateAtEndOfCurve the projectile lands at its last sample and stays (same hit id).
    looping = {**node, "Movement": {**node["Movement"], "TerminateAtEndOfCurve": False}}
    sim2 = F.Sim(fgd)
    run(sim2, F.parse_task(looping), heading=0.0)
    p2 = projs(sim2)[0]
    from bloonsim.engine.projectiles import hid

    first_id = hid(p2)
    sim2.step(150)
    at = (p2.x, p2.y)
    sim2.step(10)
    assert p2.alive and p2.landed and hid(p2) == first_id and (p2.x, p2.y) == at


def test_spike_curve_scaled_to_target_and_lands(fgd):
    sim = F.Sim(fgd)
    node = {"Type": "Projectile", "NumPersists": 5, "Radius": 1, "CollisionType": "Continual",
            "OnlyCollidePastCutOff": True,
            "Movement": {"Type": "MotionCurve", "Curves": [[[0, 0], [0.9, 0], [1, 0], [1, 0]]], "Speed": 115.0,
                         "TerminateAtEndOfCurve": False},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 130.0, 100.0, health=100.0, ms=sim.ms)  # on the way
    run(sim, F.parse_task(node), target_point=(160.0, 100.0))
    p = projs(sim)[0]
    sim.step(40)
    assert p.landed and abs(p.x - 160.0) < 0.5 and abs(p.y - 100.0) < 0.5
    assert hp(sim, bid) == 100.0  # no collision before landing


def test_homing_target_movement(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 200.0, 100.0, ms=sim.ms)  # to the right
    sim.step()
    node = {"Type": "Projectile", "NumPersists": 1, "Radius": 2, "CollisionType": "Once",
            "Movement": {"Type": "Target", "Speed": 320, "TurnSpeed": 960, "TargetRange": 900, "SeekAngle": 360,
                         "CutOffDistance": 800, "TargetMode": "First"},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    run(sim, F.parse_task(node), heading=0.0)  # launched upwards
    sim.step(40)
    b = sim.side.bloons
    assert bool(b.popped[0]) or not bool(b.alive[0])
    assert bid


def test_goto_target_ricochet(fgd):
    # [VERIFY] CGoToTargetMovement::OnCollision runs before the bloon's ring is written: a popped bloon is skipped
    # and the glaive goes on to the nearest other bloon; a surviving bloon is chosen again (then the glaive reaches
    # the point and terminates, CGoToTargetMovement::Process).
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Ceramic", 150.0, 160.0, ms=sim.ms)
    c = F.add_bloon(sim.side, fgd, "Ceramic", 150.0, 400.0, ms=sim.ms)
    sim.step()
    node = {"Type": "Projectile", "NumPersists": 5, "Radius": 3, "CollisionType": "Once",
            "Movement": {"Type": "GoToTarget", "Speed": 500, "NextTargetRange": 180, "DestroyWhenNoTarget": True},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    run(sim, F.parse_task(node), target_bloon=a, target_point=(150.0, 100.0))
    p = projs(sim)[0]
    sim.step(40)
    assert a in sim.popped_at and hp(sim, b) == 9 and hp(sim, c) == 10
    assert not p.alive  # b survives -> chosen again -> point reached -> terminated


def test_goto_target_ricochet_through_popped_bloons(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Red", 150.0, 160.0, ms=sim.ms)
    c = F.add_bloon(sim.side, fgd, "Red", 150.0, 400.0, ms=sim.ms)
    sim.step()
    node = {"Type": "Projectile", "NumPersists": 5, "Radius": 3, "CollisionType": "Once",
            "Movement": {"Type": "GoToTarget", "Speed": 500, "NextTargetRange": 180, "DestroyWhenNoTarget": True},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    run(sim, F.parse_task(node), target_bloon=a, target_point=(150.0, 100.0))
    p = projs(sim)[0]
    sim.step(40)
    bl = sim.side.bloons
    gone = lambda bid: not any(int(bl.id[r]) == bid and bool(bl.alive[r]) and not bool(bl.popped[r])  # noqa: E731
                               for r in range(int(bl.n)))
    assert gone(a) and gone(b) and not gone(c)
    assert not p.alive  # no bloon within NextTargetRange after b -> destroyed


def test_rotate_around_tower(fgd):
    F.simple_tower(fgd, "G", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    from bloonsim.engine import towers as T

    tw = T.create_tower(sim.side, fgd, sim.ctx(), "G", 100.0, 100.0, owner=0, price_paid=0.0)
    node = {"Type": "Projectile", "NumPersists": -1, "Radius": 5, "CollisionType": "Once",
            "Movement": {"Type": "RotateAroundTower", "Speed": 360, "Offset": 32, "InitialAngle": 0,
                         "TerminateOnCompletedRevolution": True},
            "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}
    run(sim, F.parse_task(node), tower=tw)
    p = projs(sim)[0]
    # [VERIFY] game angles (CRotateAroundTowerMovement @0x10040fd06): 0 = screen +x, clockwise
    assert (p.x, p.y) == pytest.approx((132.0, 100.0))
    sim.step(15)
    assert (p.x, p.y) == pytest.approx((100.0, 132.0), abs=0.01)
    sim.step(46)
    assert not p.alive


def test_return_to_sender_fallback_grab_and_return(fgd):
    F.simple_tower(fgd, "C", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    from bloonsim.engine import towers as T

    tw = T.create_tower(sim.side, fgd, sim.ctx(), "C", 100.0, 100.0, owner=0, price_paid=0.0)
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 142.0, ms=sim.ms)
    sim.step()
    node = {"Type": "Projectile", "NumPersists": -1, "CollisionType": "None", "CollidesOnlyWithTarget": True,
            "Radius": 1, "TasksToProcessOnCollision": [1], "TasksToProcessOnTerminate": [0],
            "Movement": {"Type": "ReturnToSender", "Speed": 5000, "ReturnSpeed": 420, "StartOnTarget": True},
            "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 3},
                      {"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}
    run(sim, F.parse_task(node), tower=tw, target_bloon=bid)
    p = projs(sim)[0]
    assert (p.x, p.y) == (100.0, 142.0)
    sim.step()
    assert hp(sim, bid) == 9  # grabbed: on-hit list
    sim.step(10)
    assert not p.alive and hp(sim, bid) == 6  # returned: terminate list on the carried bloon


def test_random_fire_path_only_and_wait(fgd):
    sim = F.Sim(fgd)
    fgd.maps["fake"] = F.fake_track_map(track_x=150, half_width=3)
    F.simple_tower(fgd, "S", {"TargetRange": 10.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    from bloonsim.engine import towers as T

    tw = T.create_tower(sim.side, fgd, sim.ctx(), "S", 120.0, 100.0, owner=0, price_paid=0.0)
    s0 = tw.rng_state
    node = {"Type": "RandomFire", "Range": 100, "OnlyTargetPathLocations": True, "FireFullRange": True,
            "Tasks": [STILL]}
    run(sim, F.parse_task(node), tower=tw, origin=(120.0, 100.0))
    from bloonsim.rng import minstd_next

    assert tw.rng_state == minstd_next(s0)  # one tower-RNG step seeds the Lehmer generator
    p = projs(sim)[0]
    assert (p.x, p.y) == (120.0, 100.0)  # the child fires from the tower...
    assert math.sin(p.heading) * 100.0 >= 27.0  # ...towards a point on the path strip (x in [147, 153])
    waited = {**node, "WaitTimeRange": [0.5, 0.5]}
    run(sim, F.parse_task(waited), tower=tw, origin=(120.0, 100.0))
    assert len(projs(sim)) == 1
    sim.step(31)
    assert len(projs(sim)) == 2


def test_ray_intersect(fgd):
    sim = F.Sim(fgd)
    on = [F.add_bloon(sim.side, fgd, "Red", 100.0 + 20 * i, 100.0, ms=sim.ms) for i in range(1, 6)]
    off = F.add_bloon(sim.side, fgd, "Red", 150.0, 150.0, ms=sim.ms)
    sim.step()
    from bloonsim.data.towers import WeaponSpec

    node = F.parse_task({"Type": "RayIntersect", "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]})
    # [WS9] the ray is TargetRange long (Mod.TargetRange of the weapon)
    sim.gd.weapons[("X", "x.weapon")] = WeaponSpec(file="x.weapon", folder="X", params={"TargetRange": 200.0},
                                                   tasks=(node,))
    tasks.run_task(node, tctx(sim, heading=math.pi / 2))
    assert all(hp(sim, i) == 0 for i in on) and hp(sim, off) == 1


def test_damage_spread_pool(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 100.0, distance=50.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Ceramic", 105.0, 100.0, distance=40.0, ms=sim.ms)
    sim.step()
    node = {"Type": "DamageSpread", "Amount": 15, "DamageType": "Plasma", "Range": 50, "MaxTargets": -1}
    run(sim, F.parse_task(node), hit_row=0)
    assert sorted([hp(sim, a), hp(sim, b)]) == [0.0, 5.0]


def test_remove_status_camo(fgd):
    from bloonsim.constants import STATUS_FLAGS

    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, camo=True, ms=sim.ms)
    sim.side.bloons.statuses[bid] = {STATUS_FLAGS["Camo"]: object()}
    run(sim, F.parse_task({"Type": "RemoveStatusEffect", "Status": "Camo"}), hit_row=0)
    assert not sim.side.bloons.camo[0] and STATUS_FLAGS["Camo"] not in sim.side.bloons.statuses[bid]


def test_status_effect_placeholder_and_filter(fgd, monkeypatch):
    from bloonsim.engine import status

    calls = []
    monkeypatch.setattr(status, "apply_status", lambda *a, **k: calls.append(a[3]) or True)
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, ms=sim.ms)
    F.add_bloon(sim.side, fgd, "MOAB", 100.0, 100.0, ms=sim.ms)
    run(sim, F.parse_task({"Type": "StatusEffect", "Status": ""}), hit_row=0)
    flt = {"Exclude": {"BloonType": ["MOAB", "BFB", "ZOMG"]}}
    run(sim, F.parse_task({"Type": "StatusEffect", "Status": "MultiLayerDamage", "TargetingFilter": flt}), hit_row=1)
    run(sim, F.parse_task({"Type": "StatusEffect", "Status": "MultiLayerDamage", "TargetingFilter": flt}), hit_row=0)
    assert calls == [0]


def test_round_end_keeps_projectiles_by_default(fgd):
    # [WS9] CProjectile ctors set RemoveOnRoundEnd (+0x299) = false; ReadTask uses ReadIfExists @0x1000b6294.
    sim = F.Sim(fgd)
    run(sim, F.parse_task(STILL))
    run(sim, F.parse_task({**STILL, "RemoveOnRoundEnd": True}))
    sim.step()
    a, b = projs(sim)
    tasks.on_round_end(sim.ms, fgd, sim.ctx())
    assert a.alive and not b.alive


def test_live_task_created_in_tasks_pass_runs_next_tick(fgd):
    sim = F.Sim(fgd)
    # TimeDelay 0.01 (was 0): TimerFire counts down and FireAt runs Process(0) at once (CTimerFireTask::Process
    # 0x100497b48), so a 0 delay fires at creation; 0.01 < dt fires in the next TASKS pass
    node = {"Type": "TimerFire", "TimeDelay": 0.01, "Tasks": [STILL]}
    run(sim, F.parse_task(node))
    assert projs(sim) == []
    sim.step()  # the timer fires during TASKS: its projectile is pending, appended after the pass
    p = projs(sim)[0]
    assert p.elapsed == 0.0
    sim.step()
    assert p.elapsed > 0.0


def test_clean_targets_clears_removed_bloons(fgd):
    sim = F.Sim(fgd)
    bid = F.add_bloon(sim.side, fgd, "Red", 300.0, 300.0, ms=sim.ms)
    run(sim, F.parse_task(STILL), target_bloon=bid)
    p = projs(sim)[0]
    sim.side.bloons.alive[0] = False
    tasks.clean_targets(sim.ms, fgd, sim.ctx())
    assert p.target_bloon is None


def test_unknown_knob_fallbacks_strict(fgd):
    from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig

    sim = F.Sim(fgd, F.make_state(UnknownsConfig(strict=True)))
    F.add_bloon(sim.side, fgd, "Red", 100.0, 100.0, ms=sim.ms)
    # [WS9] ChainTasks / DamageSpread / RandomFire are CONFIRMED now. [RE-BLOONS] RayIntersect's bloon radius is
    # CONFIRMED too (engine.bloons.ray_radius), so the default no longer reports UNKNOWN even in strict mode.
    node = {"Type": "RayIntersect", "Tasks": []}
    run(sim, F.parse_task(node), heading=0.0)
    assert not [e for e in sim.ms.events.events if getattr(e.kind, "name", "") == "UNKNOWN_FALLBACK"]
    assert UnknownBehaviourError  # strict mode stays importable
    sim2 = F.Sim(fgd, F.make_state(UnknownsConfig(ray_intersect_model="binary_geometry", strict=True)))
    F.add_bloon(sim2.side, fgd, "Red", 100.0, 100.0, ms=sim2.ms)
    run(sim2, F.parse_task(node), heading=0.0)
