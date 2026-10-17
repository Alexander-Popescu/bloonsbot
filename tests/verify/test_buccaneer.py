"""Monkey Buccaneer measured behaviour.  [VERIFY]

Binary: CHarpoon::OnCollision @0x1003c8056 (no sub-tasks on contact), CHarpoon::OnCutOffEnd @0x1003c8200 (all
sub-tasks at the harpoon's target), CReturnToSenderMovement::Process @0x100403a9a (OnCutOffEnd + Terminate at the
origin without StartOnTarget). Data: MOABTakedown.weapon (Harpoon, ReturnToSender 1000 / 500, Damage 20000 Plasma
+ MultiLayerDamage Kill).
"""

from __future__ import annotations

import vharness as V

from bloonsim.engine import tasks
from bloonsim.engine.tasks import TaskContext


def test_base_shot(vsim):
    s, ticks, first = V.volley(vsim, "MonkeyBuccaneer", (), target=(60.0, 0.0))
    assert len(first) == 1 and first[0].speed == 525.0 * 0.625 and first[0].private["radius"] == 10.0
    assert s.spawn_state[first[0].id][3] == 5


def test_moab_takedown_harpoon_hits_only_its_target_on_return(vsim, gd):
    s = vsim()
    tw = s.place("MonkeyBuccaneer", 100.0, 900.0, (1, 1, 1, 1))  # out of range: its own guns stay quiet
    red = s.bloon("Red", 200.0, 160.0, health=1000.0)  # on the harpoon's line
    moab = s.bloon("MOAB", 300.0, 160.0)
    task = gd.weapons[("MonkeyBuccaneer", "MOABTakedown.weapon")].tasks[0]
    assert task.type == "Harpoon"
    tc = TaskContext(side=s.side, gd=s.gd, ctx=s.ctx(), owner_player=0, origin=(100.0, 160.0), tower=tw,
                     ref=("weapon", "MonkeyBuccaneer", "MOABTakedown.weapon"), path=(0,), heading=1.5707963,
                     target_bloon=moab)
    tasks.run_task(task, tc)
    hp0 = s.health(moab)
    s.step(5)  # flying out at 1000 u/s through the Red
    assert s.health(red) == 1000.0  # contact fires nothing
    assert s.health(moab) == hp0
    s.step(60)  # back at 500 u/s, dragging the MOAB; at the origin every sub-task fires on it
    b = s.side.bloons
    row = b.id.tolist().index(moab)
    assert s.health(red) == 1000.0
    assert bool(b.popped[row]) or not bool(b.alive[row])


# ---- [tv-bucc] values read from the real Sandbox trace btdb_20261017_001524_p99111_m1 (tower id 607) ---------------
#: purchase order of the trace (0/0 .. 4/0, 4/1, 4/2) -> {slot: (cooldown, range)} recorded after each step
TRACE_TIERS = [
    ((), {0: (1.0, 112.5)}),
    ((0,), {0: (0.77, 112.5)}),
    ((0, 0), {0: (0.77, 131.25)}),
    ((0, 0, 0), {0: (0.14, 131.25)}),
    ((0, 0, 0, 0), {5: (2.0, 625.0)}),  # Aircraft Carrier removes the cannon (slot 0 "")
    ((0, 0, 0, 0, 1), {1: (0.52, 131.25), 5: (2.0, 625.0)}),  # Grape Shot gets Faster Shooting + Longer Cannons
    ((0, 0, 0, 0, 1, 1), {1: (0.52, 131.25), 4: (1.0, 112.5), 5: (2.0, 625.0)}),  # Crows Nest: no range bonus
]


def test_weapon_slots_cooldowns_and_ranges_per_tier_match_the_trace(vsim):
    from bloonsim.engine import towers as T
    from bloonsim.engine import weapons as W

    for seq, want in TRACE_TIERS:
        s = vsim()
        tw = s.place("MonkeyBuccaneer", 100.0, 160.0, seq)
        specs = T.spec(s.gd, tw, V.policy()).weapons
        got = {ws.slot: (round(float(W.effective_cooldown(tw, specs[ws.slot], ws)), 5),
                         float(W.weapon_range(tw, specs[ws.slot])))
               for ws in tw.weapons if ws is not None}
        assert got == want, seq


def test_crows_nest_keeps_cycling_after_its_single_shot(vsim):
    """CBaseTower::FirePlacementSequence @0x1002b1cfc fires slot 4 at the upgrade (shots 1); CWeapon::BeginFiring has
    no MaxShots test, CWeapon::Fire refuses once shots >= MaxShots: the trace shows slot 4 in wind-up on the upgrade
    tick (2600), cooldown from the next tick, wind-up again 62 ticks later (2662), shots stuck at 1."""
    from bloonsim.engine.towers import WeaponPhase

    s = vsim()
    tw = s.place("MonkeyBuccaneer", 100.0, 160.0, (0, 0, 0, 0, 1, 1))
    s.bloon("Red", 160.0, 160.0, health=1000.0)
    ws = next(w for w in tw.weapons if w is not None and w.slot == 4)
    assert ws.shots_this_round == 1 and ws.target is None
    phases = []
    for _ in range(64):
        s.step()
        phases.append(ws.phase)
    assert phases[0] == WeaponPhase.WINDUP and phases[1] == WeaponPhase.COOLDOWN
    assert phases.index(WeaponPhase.WINDUP, 1) == 62
    assert ws.shots_this_round == 1


def test_carrier_curve_is_evaluated_in_world_coordinates():
    """The first carrier curve of the trace: user tower L and the BFB T at launch (tick 2555, world coordinates).
    The plane's rotation between curve points 122 -> 124 aims the strafe the game fired at tick 2637: the strafe pair
    (ids 1684 / 1685, offsets -+5 across the heading) lies along that rotation."""
    import math

    from bloonsim.engine import aircraft as A
    from bloonsim.f32 import f32

    assert A.LOGICAL_ORIGIN == {"left": (16.0, 0.0), "right": (256.0, 0.0)}
    lx, ly = f32(374.6954650878906), f32(228.83636474609375)
    tx, ty = f32(431.3128967285156), f32(166.1577606201172)
    c1 = ((lx, ly), (f32(lx + 200.0), f32(ly - 50.0)), (f32(tx + 200.0), ty), (tx, ty))
    pts, _ = A._bez_cache(c1, A.LOGICAL_ORIGIN["right"])
    rot = A.angle_from_dir(f32(pts[124][0] - pts[122][0]), f32(pts[124][1] - pts[122][1])) - 360.0
    pair = math.degrees(math.atan2(188.9119873046875 - 179.53738403320312, 542.9514770507812 - 539.4705200195312))
    assert abs(rot - pair) < 4e-4  # the pair positions carry 6e-5 rounding (x > 512)
    assert (f32(pts[124][0] + 256.0), pts[124][1]) == (f32(541.2109985351562), f32(184.2246856689453))
