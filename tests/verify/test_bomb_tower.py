"""Bomb Tower measured behaviour.  [VERIFY]

Binary: CProjectile::OnCollision @0x10041a932 (collision sub-tasks get FireAt(projectile position, direction,
bloon)), CAreaOfEffectTask::FireAt @0x10039bab0 (centre = that position), CMultiFireTask::FireAt @0x100417c10
(unaimed frags start at screen +x; MarkIDForProjectiles marks the bomb's target). Data: BombTower.weapon
(CD 1.3428571429 + FD 0.17 -> 81 + 11 ticks; bomb r5 v600; AoE 60, max 40; frags 8 x 45 deg, v500).
[merge] World units (ES §1.5): TargetRange 125, Speed 600, AoE Range 60 are read x 0.625 (78.125, 375, 37.5).
"""

from __future__ import annotations

import math

import vharness as V


def _setup(vsim, seq):
    s = vsim()
    s.place("BombTower", 100.0, 160.0, seq)
    tb = s.bloon("Red", 170.0, 160.0, health=1000.0, distance=50.0)  # the target (First), d = 70 < 78.125
    b2 = s.bloon("Red", 140.0, 185.0, health=1000.0, distance=1.0)  # off the bomb's line
    return s, tb, b2


def test_interval_and_bomb(vsim):
    _s, ticks, first = V.volley(vsim, "BombTower", (), target=(60.0, 0.0))
    assert V.intervals(ticks) == {92}
    assert len(first) == 1 and first[0].speed == 375.0 and first[0].private["radius"] == 5.0


def test_explosion_is_centred_on_the_bomb_not_the_bloon(vsim):
    s, tb, b2 = _setup(vsim, ())
    s.step(60)
    # b2 is 39.1 from the target bloon (> Range 37.5 + HitAddon 0) but ~29.8 from the bomb at impact (x = 156.25)
    assert math.hypot(170.0 - 140.0, 160.0 - 185.0) > 37.5
    assert s.health(b2) == 999.0 and s.health(tb) == 999.0


def test_frag_bombs_unaimed_ring_from_impact_point(vsim):
    s, tb, _b2 = _setup(vsim, (0, 0))
    s.step(60)
    ticks = s.fire_ticks()
    frags = s.new_projectiles(ticks[1])
    assert len(frags) == 8
    assert sorted(round(V.heading_deg(p), 3) for p in frags) == sorted((90.0 + 45.0 * i) % 360.0 for i in range(8))
    assert {(s.spawn_state[p.id][0], s.spawn_state[p.id][1]) for p in frags} == {(156.25, 160.0)}
    # MarkIDForProjectiles: the frags share one hit id already in the target's ring -> only the AoE hit it
    assert s.health(tb) == 999.0
